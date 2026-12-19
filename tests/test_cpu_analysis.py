"""CPU inference and reuse of the pitch signal."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from vocalpitchlab.analysis.production_pipeline import analyze
from vocalpitchlab.audio.audio_io import pitch_samples
from vocalpitchlab.audio.separation_execution import cpu_rotations
from vocalpitchlab.runtime import resource_policy


class CpuAnalysisTests(unittest.TestCase):
    def test_worker_respects_battery_saver_and_explicit_scheduling(self):
        kernel = Mock()

        def power(status):
            status._obj.ac, status._obj.saver = ac, saver
            return True

        def policy(process, kind, info, length):
            self.assertEqual((kind, length), (4, 12))
            info._obj.control = info._obj.state = mask
            return True

        kernel.GetSystemPowerStatus.side_effect = power
        kernel.GetProcessInformation.side_effect = policy
        with patch('ctypes.windll', SimpleNamespace(kernel32=kernel), create=True), patch('os.name', 'nt'):
            for ac, saver, mask in [(0, 0, 0), (1, 1, 0), (1, 0, 1)]:
                self.assertFalse(resource_policy.request_cpu_performance())
            kernel.SetProcessInformation.assert_not_called()
            ac, saver, mask = 1, 0, 4
            self.assertTrue(resource_policy.request_cpu_performance())
            state = kernel.SetProcessInformation.call_args.args[2]._obj
            self.assertEqual((state.version, state.control, state.state), (1, 5, 4))

    def test_smaller_thread_budget_is_preserved(self):
        import torch
        with patch.object(torch, 'get_num_threads', return_value=2), patch.object(torch, 'set_num_threads') as threads:
            resource_policy.limit_analysis_threads()
        threads.assert_not_called()

    def test_cached_stems_do_not_leave_the_framework_thread_default(self):
        import torch
        with patch.object(resource_policy, 'hardware', return_value={'device': 'cpu'}), \
                patch.object(resource_policy, 'device', return_value='cpu'), \
                patch.object(torch, 'get_num_threads', return_value=16), patch.object(torch, 'set_num_threads') as threads, \
                patch('vocalpitchlab.analysis.production_pipeline.prepare_stems', return_value=({}, 'key')), \
                patch.object(resource_policy, 'clear'):
            analyze('cached.wav', 'mel_bs', stems_only=True)
        threads.assert_called_once_with(4)

    def test_rotations_match_paired_channels_and_restore_after_failure(self):
        import torch
        original = object()
        module = SimpleNamespace(_rotate_queries_or_keys=original)
        other = SimpleNamespace(_rotate_queries_or_keys=original)
        angles = torch.linspace(0, 3, 12).reshape(3, 4)
        frequencies = Mock(return_value=angles.repeat_interleave(2, dim=-1))
        name = 'audio_separator.separator.uvr_lib_v5.roformer'
        modules = {name: SimpleNamespace(mel_band_roformer=module, bs_roformer=other),
                   name+'.rotary': SimpleNamespace(_float32_frequencies=frequencies)}
        # Like Q and K, these are strided views of a joint projection.
        q, k, _ = torch.arange(144, dtype=torch.float32).view(3, 3, 2, 8).permute(1, 2, 0, 3)
        embedding = object()
        with patch.dict('sys.modules', modules), self.assertRaisesRegex(RuntimeError, 'interrupted'):
            with cpu_rotations(lead=False):
                self.assertIs(other._rotate_queries_or_keys, original)
                for x in (q, k):
                    a, b = x[..., ::2], x[..., 1::2]
                    expected = torch.stack((a*angles.cos()-b*angles.sin(), a*angles.sin()+b*angles.cos()), -1)
                    torch.testing.assert_close(module._rotate_queries_or_keys(embedding, x), expected.flatten(-2))
                raise RuntimeError('interrupted')
        self.assertIs(module._rotate_queries_or_keys, original)
        frequencies.assert_called_once()

    def test_prepared_pitch_samples_are_reused(self):
        audio = np.arange(882, dtype=np.float32).reshape(441, 2)
        with patch('librosa.resample', return_value=np.zeros(160, dtype=np.float32)) as resample:
            samples = pitch_samples(audio, 44100)
            self.assertIs(pitch_samples(samples, 16000), samples)
        resample.assert_called_once()
        np.testing.assert_array_equal(resample.call_args.args[0], audio.mean(axis=1))
