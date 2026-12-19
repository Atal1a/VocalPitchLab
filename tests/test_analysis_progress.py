"""Progress represents finished chunks and never completes a job before publication."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from vocalpitchlab.analysis.analysis_progress import SegmentProgress
from vocalpitchlab.analysis.pipeline_timing import Timeline
from vocalpitchlab.analysis.production_pipeline import prepare_stems
from vocalpitchlab.audio.vocal_separator import separate_file


class AnalysisProgressTests(unittest.TestCase):
    def test_rate_limit_eta_and_retry(self):
        events = []
        report = SegmentProgress(15, 35, lambda **data: events.append(data))
        with patch('vocalpitchlab.analysis.analysis_progress.monotonic', side_effect=[0, 4, 5, 6, 6.1, 7, 8, 9]):
            for done in range(5):
                report.update(done, 10)
            self.assertEqual([e['segmentDone'] for e in events], [0, 1, 2, 3])
            self.assertEqual([e['segmentEta'] for e in events], [-1, -1, -1, 7])
            report.update(0, 0)
            list(report.iterate([1]))
        self.assertEqual(events[-3], dict(progress=21, segmentDone=0, segmentTotal=0, segmentEta=-1))
        self.assertEqual(events[-1], dict(progress=34, segmentDone=1, segmentTotal=1, segmentEta=-1))

    def test_failed_chunk_is_not_counted_and_model_can_be_reused(self):
        class Instance:
            @staticmethod
            def _roformer_chunk_starts(length, size, step):
                return [0, 10, 13]

        class Separator:
            model_instance = Instance()
            def separate(self, source, custom_output_names):
                for offset in self.model_instance._roformer_chunk_starts(33, 20, 10):
                    if offset == 10:
                        raise RuntimeError('Interrupted')

        model = Separator()
        events = []
        report = SegmentProgress(35, 60, lambda **data: events.append(data))
        with patch('vocalpitchlab.analysis.analysis_progress.monotonic', side_effect=[0, 1]):
            with self.assertRaisesRegex(RuntimeError, 'Interrupted'):
                separate_file(model, 'song.wav', report)
        self.assertEqual([e['segmentDone'] for e in events], [0, 1])
        self.assertNotIn('_roformer_chunk_starts', vars(model.model_instance))

    def test_stage_ranges_for_analysis_and_stems_only(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'recording.wav'
            sf.write(source, np.zeros((2000, 2)), 44100)

            def cached(name, signature, produce, **kwargs):
                metrics[name] = dict(content=dict(audio=name))
                if name == 'decode' or cache_hit:
                    return dict(audio=source)
                folder = source.parent / name
                folder.mkdir(exist_ok=True)
                return produce(folder)

            def separate(audio, sr, device, folder, *, lead, progress):
                list(progress.iterate([0]))
                return audio

            for mode, stems_only, expected in [('mel_bs', False, [15, 34, 35, 59]),
                                                ('mel_bs', True, [15, 54, 55, 99]),
                                                ('bs_only', True, [15, 99]),
                                                ('mel_roformer', True, [15, 99])]:
                for cache_hit in (False, True):
                    metrics, events = {}, []
                    with self.subTest(mode=mode, stems=stems_only, cache=cache_hit), \
                            patch('vocalpitchlab.audio.vocal_separator.separate', separate):
                        prepare_stems(source, mode, lambda *args: None, None, 'cpu', {}, cached, metrics,
                                      Timeline(), stems_only=stems_only,
                                      segment_progress=lambda **data: events.append(data))
                        self.assertEqual([e['progress'] for e in events], [] if cache_hit else expected)
