"""Qt Quick frontend bridge. Analysis stays in the existing Python worker."""
import csv,hashlib,json,sys,uuid,subprocess,math,os,time,re,shutil
from collections import OrderedDict, defaultdict, deque
from functools import cmp_to_key
from zipfile import BadZipFile
from vocalpitchlab.audio import VIDEO_FORMATS
from vocalpitchlab.analysis.recording import decoded_hash, prepared_original, recording_request, same_recording, source_signature
from vocalpitchlab.analysis.analysis_cache import digest_file
from vocalpitchlab.runtime.paths import APP_ROOT, DATA_ROOT, prepare, worker_python
from vocalpitchlab.runtime.playback import configure_backend
configure_backend(DATA_ROOT)
from vocalpitchlab.ui.localization import LANGUAGES, LocalizedEngine, compute_status, localized
from vocalpitchlab.ui.plot_support import PresentationClock, lod_stride, stable_envelope, vocal_loudness, melody_outline, vocal_gain, bar_phase, beat_period, grid_ticks
from vocalpitchlab.ui.plot_layers import PlotLayers
# Python paint callbacks must share the GUI thread; a threaded scene graph can
# deadlock synchronous window grabs while the GUI thread holds Python's GIL.
os.environ.setdefault('QSG_RENDER_LOOP','basic')
from pathlib import Path
import numpy as np
from PySide6.QtCore import QCollator,QObject,Signal,Slot,Property,Qt,QEvent,QUrl,QTimer,QProcess,QProcessEnvironment,QLockFile,QRectF,QElapsedTimer,QStandardPaths,QThread
from PySide6.QtGui import QGuiApplication,QColor,QPen,QPainterPath,QFont,QFontDatabase,QImage,QPainter,QLinearGradient,QIcon
from PySide6.QtQml import qmlRegisterType
from PySide6.QtQuick import QQuickPaintedItem, QQuickWindow
from PySide6.QtMultimedia import QMediaPlayer,QAudioOutput

ROOT=APP_ROOT
MAX_PITCH_SPAN = 7 * 12
prepare()
FORMATS={'.mp3','.wav','.flac','.m4a','.aac','.ogg','.wma','.aiff'} | VIDEO_FORMATS
LABELS={'crepe_full':'CREPE 完整版','crepe_tiny':'CREPE 轻量版','rmvpe_vocals':'RMVPE','tuned_vocals':'调参候选'}
COLORS={'crepe_full':'#0072b2','crepe_tiny':'#b45309','rmvpe_vocals':'#b01874','tuned_vocals':'#111827'}
PITCH_MODES={'fusion':'tuned_vocals','crepe':'crepe_full','rmvpe':'rmvpe_vocals','tracked':'rmvpe_tracked','fcpe':'fcpe'}
LABELS.update(rmvpe_tracked='RMVPE 连续',fcpe='FCPE');COLORS.update(rmvpe_tracked='#0072b2',fcpe='#b01874')
TRACK_KEYS=('melody','harmony','instrumental')
TRACK_LABELS={'melody':'主旋律','harmony':'和声','instrumental':'伴奏'}
TRACK_COLORS={'melody':('#6badff','#0071e3'),'harmony':('#f2b05e','#c27412'),'instrumental':('#63d3a6','#0f8a5f')}
DEFAULT_TRACK='melody'
FLAT_LOUDNESS=(np.array([0.]),np.array([.5]))
def clock(t):return f'{int(t)//60:02d}:{t%60:05.2f}'


def elapsed_time(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f'{minutes:02d}:{seconds:02d}'


def note(m):
    if not np.isfinite(m):return '—'
    n=int(round(m));return ['C','C#','D','D#','E','F','F#','G','G#','A','A#','B'][n%12]+str(n//12-1)
def write_json(path,value,*,indent=2):
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,ensure_ascii=False,indent=indent),encoding='utf-8');temp.replace(path)


def read_library(path):
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if (not isinstance(data, dict) or not isinstance(data.get('songs'), list)
            or not isinstance(data.get('jobs', []), list) or not isinstance(data.get('settings', {}), dict)
            or not isinstance(data.get('last_song', 0), int)
            or any(not isinstance(s, dict) or not {'name', 'duration'} <= s.keys() for s in data['songs'])
            or any(not isinstance(j, dict) or not {'id', 'state', 'source'} <= j.keys() for j in data.get('jobs', []))):
        raise ValueError('Invalid library index')
    return data


def read_view(path, song):
    try:
        view = json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else song.get('view', {})
    except (OSError, ValueError):
        return {}
    if not isinstance(view, dict):
        return {}
    result = {}
    for key in ('position', 'span', 'detailSpan', 'low', 'high'):
        value = view.get(key)
        if type(value) in (float, int) and abs(value) <= sys.float_info.max:
            result[key] = value
    if isinstance(view.get('source'), str):
        result['source'] = view['source']
    if isinstance(view.get('activeTrack'), str):
        result['activeTrack'] = view['activeTrack']
    visible = view.get('visibleTracks')
    if isinstance(visible, list) and all(isinstance(item, str) for item in visible):
        result['visibleTracks'] = [item for item in visible if item in TRACK_KEYS]
    volumes = view.get('trackVolumes')
    if isinstance(volumes, dict):
        result['trackVolumes'] = {key: float(np.clip(value, 0, 1)) for key, value in volumes.items()
                                  if key in TRACK_KEYS and isinstance(value, (int, float)) and not isinstance(value, bool)}
    muted = view.get('trackMuted')
    if isinstance(muted, dict):
        result['trackMuted'] = {key: bool(value) for key, value in muted.items()
                                if key in TRACK_KEYS and isinstance(value, bool)}
    return result

def local_path(value):return Path(QUrl(value).toLocalFile()) if str(value).startswith('file:') else Path(value)


def source_key(source):
    return os.path.normcase(os.path.abspath(source)) if source else ''


def pending_match(job, signature, separation, stems_only):
    if job.get('signature') != signature:
        return False
    # A quick analysis cannot provide stems from a separation model.
    return job.get('separation') == separation if stems_only else not job.get('stems_only')


def audio_files(song):
    """Pair the playable tracks with their own digest for cache validation."""
    audio = song.get('audio', {})
    mode = song.get('algorithm', {}).get('separation')
    stages = song.get('stage_cache', {})
    for path, stage in ((audio.get('original'), 'decode'),
                        (audio.get('vocals'), 'lead' if mode in ('mel_bs', 'bs_only') else 'vocals'),
                        (song.get('full_vocals'), 'vocals')):
        if path:
            yield path, stages.get(stage, {}).get('content', {}).get('audio')
    for track in (song.get('tracks') or {}).values():
        if not isinstance(track, dict) or not track.get('audio'):
            continue
        yield track['audio'], track.get('audio_sha256')


def playable_audio(song, damaged=()):
    import soundfile as sf
    audio = song.get('audio', {})
    if not audio.get('original') or not audio.get('vocals'):
        return False
    expected = song.get('duration')
    try:
        for path in dict(audio_files(song)):
            if path in damaged:
                return False
            info = sf.info(path)
            if info.frames <= 0 or (expected is not None and abs(info.duration - expected) > .05):
                return False
            if expected is None:
                expected = info.duration
    except (OSError, sf.LibsndfileError):
        return False
    return True


def complete_stems(song, damaged=()):
    from vocalpitchlab.audio.stem_export import stem_sources
    # A missing WAV can leave individual tracks exportable, but not the full set.
    expected = 3 if song['algorithm']['separation'] == 'mel_bs' else 2
    return playable_audio(song, damaged) and len(stem_sources(song)) == expected


def load_song_result(song):
    from vocalpitchlab.analysis.presentation_results import read_curve

    if not playable_audio(song):
        raise ValueError('Invalid playback audio')
    tracks = song.get('tracks')
    if tracks:
        primary_track = tracks.get('melody') or next(iter(tracks.values()))
        curves = {k: p for k, p in primary_track.get('curves', {}).items() if Path(p).is_file()}
        primary = next((k for k in ['rmvpe_tracked', 'rmvpe_vocals', 'tuned_vocals', 'crepe_full'] if k in curves), None)
        if primary is None:
            raise ValueError('Missing primary pitch curve')
        times, values, _ = read_curve(curves[primary])
        if not len(times):
            raise ValueError('Empty pitch timeline')
        notes = []
        notes_path = primary_track.get('notes')
        if notes_path and Path(notes_path).is_file():
            notes = json.loads(Path(notes_path).read_text(encoding='utf-8'))['notes']
            if not isinstance(notes, list):
                raise ValueError('Invalid note events')
        return curves, primary, {primary: (times, values)}, notes
    curves = {k: p for k, p in song['curves'].items() if Path(p).is_file()}
    if song.get('result_format') == 2 and len(curves) != len(song['curves']):
        raise ValueError('Missing analysis curve')
    if 'rmvpe_tracked' not in curves or 'fcpe' not in curves:
        from vocalpitchlab.analysis.pitch_models import result_folder
        experiment = result_folder(song)
        if (experiment/'report.json').is_file():
            for key in ['rmvpe_tracked', 'fcpe']:
                path = experiment/(key+'.csv')
                if key not in curves and path.is_file():
                    curves[key] = str(path)
    primary = next((k for k in ['rmvpe_tracked', 'rmvpe_vocals', 'tuned_vocals', 'crepe_full'] if k in curves), None)
    if primary is None:
        raise ValueError('Missing primary pitch curve')
    times, values, _ = read_curve(curves[primary])
    if not len(times):
        raise ValueError('Empty pitch timeline')
    notes = []
    notes_path = song.get('main_notes')
    if song.get('result_format') == 2 or (notes_path and Path(notes_path).is_file()):
        notes = json.loads(Path(song['main_notes']).read_text(encoding='utf-8'))['notes']
        if not isinstance(notes, list):
            raise ValueError('Invalid note events')
    return curves, primary, {primary: (times, values)}, notes


RESULT_ERRORS = (OSError, ValueError, KeyError, TypeError, EOFError, BadZipFile)


def combined_versions(*songs):
    versions = {}
    for song in songs:
        versions.update({mode: result for mode, result in song.get('analysis_versions', {}).items()
                         if same_recording(songs[-1], result)})
        mode = song.get('algorithm', {}).get('separation', 'htdemucs')
        versions[mode] = {k: v for k, v in song.items() if k not in ('analysis_versions', 'view')}
    return versions


class LibraryTags(QThread):
    """Read the cached recording headers once, without decoding samples on the UI thread."""

    def __init__(self, paths, parent):
        super().__init__(parent)
        self.paths = paths
        self.tags = {}

    def run(self):
        import soundfile as sf
        for path in self.paths:
            if self.isInterruptionRequested():
                return
            try:
                with sf.SoundFile(path) as audio:
                    self.tags[path] = (audio.title + ' ' + audio.artist).casefold()
            except (OSError, sf.LibsndfileError, UnicodeDecodeError):
                # A recording with missing or unreadable tags is still searchable by name.
                self.tags[path] = ''


class ImportHashes(QThread):
    """Verify matching sources and their published audio outside the UI thread."""
    def __init__(self, paths, results, known, parent):
        super().__init__(parent)
        self.paths = paths
        self.results = results
        self.known = known

    def run(self):
        for path in self.paths:
            if self.isInterruptionRequested():
                return
            try:
                signature = source_signature(path)
                source_hash = digest_file(path, self.isInterruptionRequested)
            except OSError:
                self.results[path] = None
                continue
            damaged = set()
            for audio, expected in self.known[source_key(path)][source_hash].items():
                if self.isInterruptionRequested():
                    return
                try:
                    if digest_file(audio, self.isInterruptionRequested) != expected:
                        damaged.add(audio)
                except OSError:
                    damaged.add(audio)
            self.results[path] = (signature, source_hash, damaged)


class StemExport(QThread):
    def __init__(self, destination, sources, protected, parent):
        super().__init__(parent)
        self.destination = destination
        self.sources = sources
        self.protected = protected
        self.message = '音轨已导出。'

    def run(self):
        from vocalpitchlab.audio.stem_export import export_wav
        try:
            if self.destination.suffix.lower() != '.wav':
                self.message = '请使用 .wav 文件扩展名。'
                return
            target = self.destination.resolve()
            cache = (DATA_ROOT / 'results' / 'stages').resolve()
            aliases = {target, self.destination.absolute()}
            if target.is_relative_to(cache) or any(
                Path(path).absolute() in aliases or Path(path).resolve() == target for path in self.protected
            ):
                self.message = '请选择其他文件名，以保留原音频和分离结果。'
                return
            export_wav(self.destination, self.sources, self.isInterruptionRequested)
        except (OSError, ValueError, RuntimeError):
            self.message = '无法导出音轨，请检查音频和保存位置。'


class CacheTask(QThread):
    """Read and verify large audio files away from the playback thread."""
    def __init__(self, root, references, confirmed, parent):
        super().__init__(parent)
        self.root = root
        self.references = references
        self.confirmed = confirmed
        self.cancelled = False
        self.plan = None
        self.removed = 0
        self.in_use = False

    def run(self):
        from vocalpitchlab.analysis.cache_storage import clean_cache, scan_cache
        from vocalpitchlab.analysis.analysis_cache import analysis_active
        try:
            if self.confirmed:
                self.removed = clean_cache(self.root, self.references, self.confirmed, self.isInterruptionRequested)
            if not self.isInterruptionRequested():
                self.plan = scan_cache(self.root, self.references, self.isInterruptionRequested)
                self.in_use = analysis_active(self.root)
        except (OSError, ValueError, RuntimeError):
            # An unreadable library means we cannot prove that the cache is unused.
            self.plan = None


class Controller(QObject):
    changed=Signal();frameChanged=Signal();contentChanged=Signal();libraryChanged=Signal()
    languageChanged=Signal(str);localizedContentChanged=Signal()
    libraryViewChanged=Signal()
    previewChanged = Signal()
    cacheChanged = Signal()

    def __init__(self,folder=None,bootstrap=True,worker=None,*,preview_of=None):
        super().__init__();self.changed.connect(self.frameChanged.emit);self.folder=Path(folder or DATA_ROOT/'library');self.folder.mkdir(parents=True,exist_ok=True);self.path=self.folder/'index.json'
        self.view_folder=self.folder/'views';self.view_folder.mkdir(exist_ok=True);self.views={}
        self.preview_owner = preview_of
        self._preview = self.preview_job = self.resume_song_id = None
        self.early_vocals = self.ready_curve = None
        self.job_stem_options = None
        self.track_states = {}
        self.active_track = DEFAULT_TRACK
        self.visible_tracks = set()
        self.notes_processes = {}
        self.save_pending = False
        self.save_retry = QTimer(self, singleShot=True, interval=1500)
        self.save_retry.timeout.connect(self.retrySave)
        self.backup = self.folder / 'index.backup.json'
        self.damaged_index = False
        recovery = ''
        if preview_of is not None:
            self.setParent(preview_of)
            self.data = dict(songs=[], settings=preview_of.settings.copy())
        elif self.path.exists() or self.backup.exists():
            try:
                self.data = read_library(self.path)
            except (FileNotFoundError, ValueError):
                self.damaged_index = self.path.exists()
                try:
                    self.data = read_library(self.backup)
                    recovery = '已从备份恢复曲库。'
                except (OSError, ValueError):
                    self.data = {'songs': []}
                    recovery = '曲库索引损坏，已保留原文件。请重新导入歌曲。'
        else:
            choices=sorted((DATA_ROOT/'results').glob('rmvpe-*/index.json')) if bootstrap else []
            self.data = {'songs': []}
            for index in reversed(choices):
                try:
                    self.data = read_library(index)
                    break
                except (OSError, ValueError):
                    continue
        self.data.setdefault('jobs',[])
        self.settings=dict(theme='system',hoverNotes=True,liveNotes=True,liveCurve=True,blocks=True,curve=True,volume=.65,pianoVolume=.65,pitchModel='tracked',noteMode='game',vocalSeparation=True,separationModel='mel_bs',compatiblePlayback=False,reduceLoad=False,beatsPerBar=4)
        self.settings.update(librarySort='import', libraryDescending=True)
        self.settings.update(self.data.get('settings',{}))
        self.library_terms = []
        self.library_tags = {}
        self.tag_reader = None
        self.libraryChanged.connect(self.libraryViewChanged.emit)
        self.libraryChanged.connect(self.read_library_tags)
        self.trash = []
        if self.settings.get('language') not in LANGUAGES:
            self.settings['language'] = LANGUAGES[0]
        self.contentChanged.connect(self.localizedContentChanged.emit)
        self.settings.update(pitchModel='tracked',noteMode='game')
        if self.settings.get('pipelineVersion')!='lead-default-v1':
            self.settings.update(separationModel='mel_bs',pipelineVersion='lead-default-v1')
        self.settings.pop('motion',None)
        from vocalpitchlab.audio.vocal_separator import available
        self.high_quality_available=available()
        self.harmony_available=available(lead=True)
        for song in self.data['songs']:song.setdefault('song_id',uuid.uuid4().hex)
        for job in self.data['jobs']:
            if job['state'] in ['running','queued']:job.update(state='interrupted',message='上次分析已中断，可重试')
        self.presentation_process=None;self.presentation_queue=[];self.presentation_active=None;self.closing=False
        self.job_started = None
        self.stage_progress = None
        self.job_timer = QTimer(self, interval=1000)
        self.job_timer.timeout.connect(self.changed.emit)
        self.cache_task = self.cache_plan = None
        self.cache_rescan = False
        self.cache_blocked = self.cache_error = False
        self.external_analysis = False
        self.cache_message = ''
        self.cache_removed = 0
        self.changed.connect(self.update_cache_access)
        self.languageChanged.connect(lambda _: self.cacheChanged.emit())
        self.pending_imports = deque()
        self.import_hashes = None
        self.stem_export = None
        self.stem_options = (None, {})
        self.stem_export_request = None
        self.process=None;self.active=None;self.display_job=None;self.buffer=b'';self.worker=Path(worker or ROOT/'main.py');self.reusable_worker=self.worker.resolve()==(ROOT/'main.py').resolve();self.worker_closing=False
        self.settings.setdefault('cleanCurve',True)
        self.curve_reliability={}
        self.song=None;self.selected=-1;self.series={};self.loudness=(np.array([0.]),np.array([.5]));self.notes=[];self.compare=set();self.message='选择或拖入歌曲，开始分析。'
        self.message_values = {}
        self.feedback_id = 0
        self.completed_song_id = None
        self.volume_save = QTimer(self, singleShot=True, interval=400)
        self.volume_save.timeout.connect(self.save)
        self.t=0.;self.span=20.;self.low=48.;self.high=72.;self.auto=False;self.show_curve=True;self.show_blocks=True
        self.beat_times=None;self.beat_accent=None;self.bpm=None;self.auto_bpm=None;self.bpm_estimated=True;self.grid_phase=0
        self.source='vocals';self.window_index=0;self.loop=False;self.pending=None;self.resume=False;self.changing=False;self.revision=0;self.buffer_seek=None
        self.loop_a=0.;self.loop_b=10.;self.loop_initialized=False;self.muted=False
        self.transport_wanted=False
        self.loop_restart=QTimer(self);self.loop_restart.setSingleShot(True);self.loop_restart.timeout.connect(self.restart_loop)
        self.show_blocks=self.settings['blocks'];self.show_curve=self.settings['curve']
        self.clock_anchor=QElapsedTimer();self.clock_anchor.start();self.anchor_t=0.;self.presentation=PresentationClock();self.presentation.reset(0,time.monotonic());self.presentation_pending=False
        self.player=QMediaPlayer(self);self.output=QAudioOutput(self);self.output.setVolume(self.settings['volume']);self.player.setAudioOutput(self.output)
        self.vocal_player=QMediaPlayer(self);self.vocal_output=QAudioOutput(self);self.vocal_player.setAudioOutput(self.vocal_output);self.vocal_output.setMuted(True)
        self.mix_players={};self.mix_outputs={};self.mix_load_queue=[];self.mix_loading=None;self.mix_load_position=0
        self.vocal_pending=False;self.vocal_player.mediaStatusChanged.connect(self.vocal_ready)
        self.audio_song=None;self.vocal_boost=1.;self.piano=None;self.preview_note=None;self.preview_until=0.;self.readout_time=-1.;self.readout_pitch='—';self.drag_view=None
        self.piano_held = False
        self.player.positionChanged.connect(self.position);self.player.mediaStatusChanged.connect(self.media)
        self.player.playbackStateChanged.connect(self.playback_changed)
        self.player.errorOccurred.connect(lambda *args:self.feedback('音频无法播放，请检查结果文件是否仍在原位置。'))
        self.presentation_visible=True
        self.timer=QTimer(self);self.timer.setTimerType(Qt.TimerType.PreciseTimer);self.timer.setInterval(16);self.timer.timeout.connect(self.tick)
        self.memory_timer=QTimer(self);self.memory_timer.setInterval(3000);self.memory_timer.timeout.connect(self.persist_view)
        if preview_of is None:
            self.memory_timer.start()
            QGuiApplication.styleHints().colorSchemeChanged.connect(lambda _:self.changed.emit())
        if self.data['songs']:self.selectSong(min(self.data.get('last_song',0),len(self.data['songs'])-1))
        self.save()
        if recovery:
            self.feedback(recovery)

    @Slot()
    def retrySave(self):
        if self.save_pending and not self.closing:
            self.save()

    def save(self):
        if self.preview_owner is not None:
            return
        self.volume_save.stop()
        self.data['settings'] = self.settings
        was_pending = self.save_pending
        try:
            if self.damaged_index:
                shutil.copyfile(self.path, self.folder / f'index.damaged-{uuid.uuid4().hex}.json')
                self.damaged_index = False
            write_json(self.path, self.data, indent=None)
        except OSError:
            self.save_pending = True
            if not self.closing and not self.save_retry.isActive():
                self.save_retry.start()
        else:
            self.save_pending = False
            self.save_retry.stop()
            if was_pending and not self.closing:
                QTimer.singleShot(0, self.start_next)
        if was_pending != self.save_pending:
            self.changed.emit()
        # Do not rebuild song delegates on selection, playback or job updates.
        signature=tuple((s['song_id'],s['name'],s['duration']) for s in self.data['songs'])
        if not self.save_pending and (was_pending or self.closing or signature != getattr(self, 'library_signature', None)):
            try:
                temporary = self.backup.with_suffix('.tmp')
                shutil.copyfile(self.path, temporary)
                temporary.replace(self.backup)
            except OSError as error:
                print(f'Library backup failed: {error}', file=sys.stderr)
        if signature!=getattr(self,'library_signature',None):
            self.library_signature=signature;self.libraryChanged.emit()
    def remember_view(self):
        if self.song and self.preview_owner is None:
            view=dict(position=self.t,span=self.span,low=self.low,high=self.high,source=self.source,detailSpan=getattr(self,'detail_span',self.default_span()),
                      activeTrack=self.active_track,visibleTracks=sorted(self.visible_tracks),
                      trackVolumes={key: round(float(state.get('volume', 1.)), 4) for key, state in self.track_states.items()
                                    if state.get('available')},
                      trackMuted={key: bool(state.get('muted')) for key, state in self.track_states.items()
                                  if state.get('available')})
            if view!=self.song_view(self.song):self.save_view(self.song,view)

    def song_view(self,song):
        key=song['song_id']
        if key not in self.views:
            path=self.view_path(key)
            self.views[key] = read_view(path, song)
        return self.views[key]

    def view_path(self,key):
        return self.view_folder/(hashlib.sha256(key.encode()).hexdigest()+'.json')

    def save_view(self,song,view):
        key=song['song_id']
        try:
            write_json(self.view_path(key), view)
        except OSError as error:
            print(f'Could not save playback position: {error}', file=sys.stderr)
            return
        self.views[key]=view
        song.pop('view',None)
    def persist_view(self):
        self.remember_view()
    def cache_in_use(self):
        return bool(self.external_analysis or self.save_pending or self.process or self.active or self.pending_imports or self.import_hashes
                    or self.stem_export or self.stem_export_request or self._preview
                    or self.presentation_process or self.presentation_queue or self.queued_job())

    def update_cache_access(self):
        if self.cache_plan:
            blocked = self.cache_in_use()
            if self.cache_blocked != blocked:
                self.cache_blocked = blocked
                self.cacheChanged.emit()

    @Property('QVariantMap', notify=cacheChanged)
    def cacheInfo(self):
        task, plan = self.cache_task, self.cache_plan
        cleaning = bool(task and task.confirmed)
        message = self.cache_message
        if task:
            message = '正在核对文件并清理缓存…' if cleaning else '正在扫描缓存…'
        elif plan and self.cache_blocked:
            message = '有任务正在使用缓存，请在任务结束后重新扫描。'
        elif plan and not message and not plan.available:
            message = '没有可清理的缓存。'
        return dict(busy=bool(task), cleaning=cleaning, error=self.cache_error,
                    canClean=bool(plan and plan.available and not task and not self.cache_blocked),
                    total=plan.total if plan else 0, available=plan.available if plan else 0,
                    count=plan.count if plan else 0, removed=self.cache_removed,
                    groups=[dict(used=used, available=free) for used, free in (plan.usage if plan else [(0, 0)] * 3)],
                    message=self.text(message))

    @Slot()
    def scanCache(self):
        if self.closing:
            return
        if not self.cache_task:
            self.run_cache_task(None)
        elif self.cache_task.cancelled:
            self.cache_rescan = True

    @Slot()
    def cleanCache(self):
        if self.closing or self.cache_task or not self.cache_plan or not self.cache_plan.available:
            return
        if self.cache_in_use():
            self.update_cache_access()
            return
        self.run_cache_task(self.cache_plan)

    def run_cache_task(self, confirmed):
        from copy import deepcopy
        # Some live references, most notably Undo and preview, are never saved to index.json.
        extra = deepcopy([self.data, self.trash, self.song, self.audio_song, self.early_vocals, self.ready_curve,
                          self._preview.song if self._preview else None, self.stem_options[0],
                          self.job_stem_options[1] if self.job_stem_options else None,
                          self.stem_export_request[0] if self.stem_export_request else None])
        self.cache_error = False
        self.cache_message = ''
        self.cache_removed = 0
        self.cache_task = CacheTask(self.folder.parent, extra, confirmed, self)
        self.cache_task.finished.connect(self.cache_finished)
        self.cacheChanged.emit()
        self.cache_task.start()

    @Slot()
    def cache_finished(self):
        task, self.cache_task = self.cache_task, None
        task.deleteLater()
        if self.closing:
            return
        if self.cache_rescan:
            self.cache_rescan = False
            self.run_cache_task(None)
            return
        if task.cancelled:
            self.cacheChanged.emit()
            return
        self.cache_plan = task.plan
        self.external_analysis = task.in_use
        self.cache_removed = task.removed
        self.cache_blocked = self.cache_in_use()
        self.cache_error = task.plan is None
        if self.cache_error:
            self.cache_message = '无法核对缓存或曲库，请检查文件后重新扫描。'
        elif task.confirmed and task.removed < task.confirmed.available:
            self.cache_message = '已跳过发生变化、被占用或无法删除的文件。'
        self.cacheChanged.emit()
        if task.confirmed:
            self.start_next()
            self.start_presentation()

    @Slot()
    def closeCache(self):
        self.cache_rescan = False
        self.cache_plan = None
        if self.cache_task and not self.cache_task.confirmed:
            self.cache_task.cancelled = True
            self.cache_task.requestInterruption()

    def text(self,source):return localized(self.settings['language'],source)
    def feedback(self, text, *, completed_song_id=None, **values):
        self.completed_song_id = completed_song_id
        self.message = text
        self.message_values = values
        self.feedback_id += 1
        self.changed.emit()
    @property
    def default_separation(self):
        mode = self.settings['separationModel']
        if self.settings['vocalSeparation']:
            return mode
        return 'bs_only' if mode == 'mel_bs' else 'original'

    @Slot(str)
    def setAnalysisMode(self, mode):
        if mode not in ('original', 'mel_roformer', 'mel_bs') or mode == self.default_separation:
            return
        self.settings.update(vocalSeparation=mode != 'original',
                             separationModel='mel_bs' if mode == 'mel_bs' else 'mel_roformer')
        self.save()
        self.changed.emit()

    @property
    def active_separation(self):
        return self.song.get('algorithm', {}).get('separation', 'htdemucs') if self.song else ''

    def queued_job(self):
        return next((job for job in self.data['jobs'] if job['state'] == 'queued'), None)

    def presented_job(self):
        return self.active or self.queued_job() or self.display_job

    @Property('QVariantList',notify=libraryChanged)
    def songs(self):return [dict(index=i,name=s['name'].replace('+-+',' · '),duration=clock(s['duration'])) for i,s in enumerate(self.data['songs'])]
    @Property('QVariantList', notify=libraryViewChanged)
    def visibleSongs(self):
        # The library's append order is the import order. Reanalysis changes the result date.
        songs = self.data['songs']
        rows = self.songs
        if self.library_terms:
            def matches(row):
                path = songs[row['index']].get('audio', {}).get('original')
                text = row['name'].casefold() + ' ' + self.library_tags.get(path, '')
                return all(term in text for term in self.library_terms)
            rows = [row for row in rows if matches(row)]
        order = self.settings['librarySort']
        descending = self.settings['libraryDescending']
        if order == 'name':
            collator = QCollator()
            collator.setNumericMode(True)
            collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            by_name = cmp_to_key(lambda left, right: collator.compare(left['name'], right['name']))
            rows.sort(key=by_name, reverse=descending)
        elif order == 'duration':
            rows.sort(key=lambda row: songs[row['index']]['duration'], reverse=descending)
        elif descending:
            rows.reverse()
        return rows

    @Slot(str)
    def searchLibrary(self, query):
        terms = query.casefold().split()
        if self.library_terms != terms:
            first_query = not self.library_terms
            self.library_terms = terms
            if first_query:
                self.read_library_tags()
            self.libraryViewChanged.emit()

    def read_library_tags(self):
        if not self.library_terms or self.tag_reader is not None:
            return
        paths = {song['audio']['original'] for song in self.data['songs'] if song.get('audio', {}).get('original')}
        paths.difference_update(self.library_tags)
        if paths:
            self.tag_reader = LibraryTags(paths, self)
            self.tag_reader.finished.connect(self.library_tags_ready)
            self.tag_reader.start()

    @Slot()
    def library_tags_ready(self):
        reader, self.tag_reader = self.tag_reader, None
        reader.deleteLater()
        if not self.closing:
            self.library_tags.update(reader.tags)
            if self.library_terms:
                self.libraryViewChanged.emit()
                # More recordings may have finished importing during this read.
                self.read_library_tags()

    @Slot(str, bool)
    def sortLibrary(self, order, descending):
        if order not in ('import', 'name', 'duration'):
            return
        if (order, descending) == (self.settings['librarySort'], self.settings['libraryDescending']):
            return
        self.settings.update(librarySort=order, libraryDescending=descending)
        self.save()
        self.libraryViewChanged.emit()
        self.changed.emit()

    @Property('QVariantList',notify=localizedContentChanged)
    def jobs(self):
        modes = {'original': '快速', 'mel_roformer': '标准', 'mel_bs': '精细', 'bs_only': '仅分离和声'}
        rows = []
        for job in self.data['jobs']:
            if job['state'] in ('complete', 'retried'):
                continue
            path = Path(job['source'])
            mode = '仅导出音轨' if job.get('stems_only') else modes.get(job.get('separation'), 'HTDemucs')
            rows.append(dict(id=job['id'], name=path.stem, fileName=path.name, state=job['state'],
                             mode=self.text(mode), message=self.text(job.get('message', '')),
                             canRetry=self.can_retry(job), canExport=bool(self.job_stems(job))))
        return rows
    @Property('QVariantList',notify=contentChanged)
    def noteRows(self):return self.notes
    @Property('QVariantList',notify=contentChanged)
    def windows(self):return [dict(label=w['label']+'  '+clock(w['start']),start=w['start'],end=w['end']) for w in self.song.get('review_windows',[])] if self.song else []
    @Property('QVariantList',notify=localizedContentChanged)
    def models(self):return [dict(key=k,label=self.text(LABELS[k]),color=COLORS[k]) for k in self.series]
    @Property(str,constant=True)
    def inputUrl(self):return QUrl.fromLocalFile(str(DATA_ROOT/'input')).toString()
    @Property(bool,notify=changed)
    def dark(self):
        return self.settings['theme']=='dark' or (self.settings['theme']=='system' and QGuiApplication.styleHints().colorScheme()==Qt.ColorScheme.Dark)
    @Property('QVariantMap',notify=frameChanged)
    def playback(self):
        active=next((n for n in self.notes if n['start']<=self.t<n['end']),None)
        pitch='—'
        if self.series and (abs(self.t-self.readout_time)>=.12 or not self.state_playing()):
            times,values=self.series[self.primary];i=int(np.clip(np.searchsorted(times,self.t,side='right')-1,0,len(values)-1));v=values[i]
            if np.isfinite(v):
                tail=values[max(0,i-7):i+1];tail=tail[np.isfinite(tail)]
                # Do not smooth over a real semitone transition or fill a gap.
                nearby=tail[abs(tail-v)<.5];v=float(np.median(nearby)) if len(nearby) else v
                cents = round((v-round(v))*100/5)*5
                pitch = note(v) + ' ' + self.text('{cents:+d} 音分').format(cents=cents)
            self.readout_pitch=pitch;self.readout_time=self.t
        elif self.series:pitch=self.readout_pitch
        return dict(position=self.t,time=clock(self.t),pitch=pitch,mainNote=active['note'] if active else '—')

    @Property('QVariantMap',notify=changed)
    def state(self):
        job=self.presented_job()
        playback=self.playback
        job_message = self.text(job.get('message','')) if job else ''
        elapsed = elapsed_time(time.monotonic() - self.job_started) if self.job_started is not None else ''
        segments = eta = ''
        if self.stage_progress and self.stage_progress['segmentTotal']:
            segments = self.text('{segmentDone} / {segmentTotal} 段').format(**self.stage_progress)
            if self.stage_progress['segmentEta'] > 0:
                eta = elapsed_time(self.stage_progress['segmentEta'])
        status = job.get('computeStatus', '') if job else ''
        device = job.get('hardware', {}).get('device') if job else None
        device_label = {'cuda': 'GPU', 'cpu': 'CPU'}.get(device, '')
        if status == '显存不足，部分阶段使用 CPU，分析较慢':
            device_label = 'GPU + CPU'
        job_text = ' · '.join(filter(None, (job_message, segments, compute_status(self.settings['language'], status))))
        preview_job = self.preview_job
        message = self.text(self.message)
        if self.message_values:
            message = message.format(**self.message_values)
        return dict(loaded=bool(self.song),selected=self.selected,title=self.song['name'].replace('+-+',' · ') if self.song else self.text('你的歌声工作台'),
          duration=self.song['duration'] if self.song else 0,position=self.t,time=clock(self.t),total=clock(self.song['duration']) if self.song else '00:00',
          playing=self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState,autoRange=self.auto,span=self.span,low=self.low,high=self.high,
          bpm=self.bpm or 0.,autoBpm=self.auto_bpm or 0.,bpmEstimated=self.bpm_estimated,
          bpmOverridden=bool(self.song and 'bpm_override' in self.song),barOffset=int(self.song.get('bar_offset',0)) if self.song else 0,
          blocks=self.show_blocks,curve=self.show_curve,source=self.source,loop=self.loop,windowIndex=self.window_index,count=len(self.notes),pitch=playback['pitch'],
          mainNote=playback['mainNote'],message=message,feedbackId=self.feedback_id,settings=self.settings,
          canOpenResult=bool(self.completed_song_id),savePending=self.save_pending,
          availablePitchModels=[k for k,v in PITCH_MODES.items() if v in self.series],
          gameNotesAvailable=bool(getattr(self,'game_notes_available',False)),
          highQualityAvailable=self.high_quality_available,
          activeSeparation=self.active_separation,
          defaultSeparation=self.default_separation, canImportStems=self.default_separation!='original',
          hasCurve=bool(self.series), hasFullVocals=bool(self.song and self.song.get('full_vocals')),
          canPreview=bool(job and (self.job_stems(job) or (job is self.active and self.ready_curve))),
          previewLabel=self.text(preview_job.get('message','')) if preview_job else '',
          previewProgress=preview_job.get('progress',0) if preview_job else 0,
          exportingStem=self.stem_export is not None,
          activeNoteMode='game' if self.settings['noteMode']=='game' and getattr(self,'game_notes_available',False) else 'classic',
          activePitchModel=next((k for k,v in PITCH_MODES.items() if v==getattr(self,'primary',None)),self.settings['pitchModel']),
          tracks=self.track_rows(),activeTrack=self.active_track,hasNotes=bool(getattr(self,'prepared_primary',None)),
          dark=self.dark,
          volume=self.settings['volume'],muted=self.muted,loopA=self.loop_a,loopB=self.loop_b,loopAText=clock(self.loop_a),loopBText=clock(self.loop_b),canUndo=bool(self.trash),
          jobElapsed=elapsed,jobStageEta=eta,jobSegments=segments,jobDevice=device_label,
          job=bool(job),jobName=Path(job['source']).name if job else '',jobText=job_text,jobProgress=job.get('progress',0) if job else 0,
          jobId=job['id'] if job else '',jobMessage=job_message,jobQueued=bool(job and job['state']=='queued'),
          jobStemsReady=bool(job and self.job_stems(job)),jobStemsOnly=bool(job and job['state']=='stems_ready'),
          running=bool(self.active),canRetry=bool(job and self.can_retry(job)))

    def state_playing(self):return self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState
    def _multi_audio(self):
        return bool(self.song and self.song.get('tracks') and self.track_states and self.preview_owner is None)

    def _ensure_mix_outputs(self):
        for track_id in TRACK_KEYS:
            state=self.track_states.get(track_id)
            if not (state and state.get('available')):
                continue
            if track_id not in self.mix_players:
                player=QMediaPlayer(self);output=QAudioOutput(self);output.setMuted(True)
                player.setAudioOutput(output)
                player.mediaStatusChanged.connect(lambda status,key=track_id:self._mix_media_status(key,status))
                player.errorOccurred.connect(lambda *args:self.feedback('音轨无法播放，请检查结果文件是否仍在原位置。'))
                self.mix_players[track_id]=player;self.mix_outputs[track_id]=output

    def _mix_media_status(self, track_id, status):
        if track_id != self.mix_loading:
            return
        if status not in (QMediaPlayer.MediaStatus.LoadedMedia,QMediaPlayer.MediaStatus.BufferedMedia,
                          QMediaPlayer.MediaStatus.InvalidMedia):
            return
        player=self.mix_players.get(track_id)
        self.mix_loading=None
        if player is not None and status != QMediaPlayer.MediaStatus.InvalidMedia:
            player.setPosition(self.mix_load_position)
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self.feedback('音轨无法加载，请检查结果文件是否仍完整。')
        self._pump_mix_load()

    def _pump_mix_load(self):
        # Windows Media Foundation can stall if several QMediaPlayers open long files at once.
        if self.mix_loading or not self.mix_load_queue:
            if not self.mix_load_queue and not self.mix_loading and self.state_playing() \
                    and self.transport_wanted and self.source != 'original':
                self._play_mix()
            return
        while self.mix_load_queue:
            track_id,path=self.mix_load_queue.pop(0)
            if not (path and Path(path).is_file()):
                continue
            self._ensure_mix_outputs()
            player=self.mix_players.get(track_id)
            if player is None:
                continue
            self.mix_loading=track_id
            player.setSource(QUrl.fromLocalFile(path))
            return

    def _play_mix(self):
        if self.source=='original' or self.mix_loading or self.mix_load_queue:
            return
        self._ensure_mix_outputs()
        for track_id,player in self.mix_players.items():
            state=self.track_states.get(track_id)
            if not (state and state.get('available')) or not player.source().isValid():
                continue
            player.setPosition(self.player.position())
            if player.playbackState()!=QMediaPlayer.PlaybackState.PlayingState:
                player.play()

    def _pause_mix(self):
        for player in self.mix_players.values():
            if player.playbackState()==QMediaPlayer.PlaybackState.PlayingState:
                player.pause()

    def _stop_mix(self):
        for player in self.mix_players.values():
            if player.playbackState()!=QMediaPlayer.PlaybackState.StoppedState:
                player.stop()

    def _sync_mix_position(self, ms):
        if self.mix_loading or self.mix_load_queue:
            self.mix_load_position=ms
        for player in self.mix_players.values():
            if player.source().isValid() and player.mediaStatus() != QMediaPlayer.MediaStatus.LoadingMedia:
                player.setPosition(ms)

    def _load_mix_sources(self, position):
        self._ensure_mix_outputs()
        self.mix_load_queue=[];self.mix_loading=None;self.mix_load_position=position
        for track_id in TRACK_KEYS:
            state=self.track_states.get(track_id)
            path=state.get('audio') if state and state.get('available') else None
            player=self.mix_players.get(track_id)
            if player is None:
                continue
            player.stop()
            if path and Path(path).is_file():
                self.mix_load_queue.append((track_id,path))
            else:
                player.setSource(QUrl())

    def apply_audio(self):
        if self._multi_audio():
            self._ensure_mix_outputs()
            if self.source=='original':
                self.output.setVolume(1.)
                self.output.setMuted(self.muted)
                for output in self.mix_outputs.values():output.setMuted(True)
                self.vocal_output.setMuted(True)
                return
            self.output.setMuted(True);self.vocal_output.setMuted(True)
            for track_id,output in self.mix_outputs.items():
                state=self.track_states.get(track_id)
                if not (state and state.get('available')):
                    output.setMuted(True);continue
                output.setVolume(float(np.clip(state.get('volume',1.),0,1)))
                output.setMuted(bool(state.get('muted',False)) or self.muted)
            return
        for output in self.mix_outputs.values():output.setMuted(True)
        state=self.track_states.get(self.active_track) or {}
        track_volume=float(state.get('volume',1.)) if state else 1.
        track_muted=bool(state.get('muted',False)) if state else False
        self.output.setVolume(self.settings['volume'])
        self.vocal_output.setVolume(min(1,self.settings['volume']*self.vocal_boost*track_volume))
        self.output.setMuted(self.muted or self.source!='original')
        self.vocal_output.setMuted(self.muted or self.source not in ('vocals','full') or track_muted)
    def vocal_ready(self,status):
        if status==QMediaPlayer.MediaStatus.BufferedMedia and getattr(self,'vocal_buffer_pending',False):
            self.vocal_buffer_pending=False;song=self.audio_song
            QTimer.singleShot(50,lambda:self.vocal_player.setPosition(self.player.position()) if not self.closing and self.audio_song is song else None)
        if not self.changing and self.vocal_pending and status in [QMediaPlayer.MediaStatus.LoadedMedia,QMediaPlayer.MediaStatus.BufferedMedia]:
            self.vocal_pending=False
            song=self.audio_song
            def start():
                if self.closing or self.audio_song is not song:return
                if self._multi_audio():self._play_mix()
                else:
                    self.vocal_player.setPosition(self.player.position())
                    if self.state_playing():self.vocal_player.play()
            QTimer.singleShot(0,start)
    @Slot(int)
    def previewPiano(self,midi):
        self.start_piano_preview(midi, hold=False)

    def start_piano_preview(self, midi, *, hold):
        if not 21<=midi<=108 or self.settings['pianoVolume']<=0:return
        try:
            if self.piano is None:self.preparePiano()
            self.piano_held = hold
            if hold:self.piano.play(midi,110,hold=True)
            else:self.piano.play(midi,110)
            self.piano_highlight(midi)
        except OSError:self.piano_failed()

    def release_piano_preview(self):
        if not self.piano_held:return
        self.piano_held = False
        self.preview_note = None
        try:
            self.piano.release()
        except OSError:self.piano_failed()
        else:self.changed.emit()

    def piano_failed(self):
        self.piano_held = False
        self.preview_note = None
        self.feedback('系统钢琴音源不可用，请检查 Windows 音频设备。')

    def preparePiano(self):
        if self.piano is None and not self.closing:
            from vocalpitchlab.audio.piano import Piano
            from vocalpitchlab.audio.sample_piano import SamplePiano
            volume = self.settings['pianoVolume']
            piano = SamplePiano(self)
            piano.set_volume(volume)
            try:
                piano.warm()
            except (OSError, RuntimeError):
                piano.close();piano.deleteLater()
                piano = Piano(self)
                piano.set_volume(volume)
            self.piano = piano
            piano.failed.connect(self.piano_failed)
            piano.played.connect(self.piano_highlight)
            piano.warm()
    @Slot(int)
    def piano_highlight(self,midi):
        self.preview_note=midi;self.preview_until=float('inf') if self.piano_held else time.monotonic()+.85
        self.changed.emit()
        if not self.piano_held:QTimer.singleShot(860,self,self.changed.emit)

    def eventFilter(self,obj,event):
        if event.type() == QEvent.Type.MouseButtonPress and isinstance(obj, QQuickWindow):
            focus = obj.activeFocusItem()
            if focus and focus.objectName() == 'songSearch' and not focus.contains(focus.mapFromScene(event.position())):
                focus.setFocus(False)
        if event.type() in [QEvent.Type.ShortcutOverride,QEvent.Type.KeyPress,QEvent.Type.KeyRelease] and event.key()==Qt.Key.Key_Space:
            focus = QGuiApplication.focusObject()
            if focus is not None and focus.objectName() == 'songSearch':
                return False
            if event.type()==QEvent.Type.KeyPress and not event.isAutoRepeat():
                (self._preview or self).togglePlay()
            event.accept();return True
        return False

    @Slot(str,'QVariant')
    def setting(self,key,value):
        if key not in self.settings:return
        if key == 'language':
            if value not in LANGUAGES or value == self.settings[key]:
                return
            self.settings[key] = value
            self.readout_time = -1.
            self.save()
            self.languageChanged.emit(value)
            self.localizedContentChanged.emit()
            self.changed.emit()
            return
        if key in ['pitchModel','noteMode','pipelineVersion']:return
        if key in ('reduceLoad', 'vocalSeparation') and (not isinstance(value,bool) or self.settings[key]==value):return
        if key=='compatiblePlayback':
            if not isinstance(value,bool) or self.settings[key]==value:return
            self.settings[key]=value;self.save()
            self.feedback('兼容播放设置已保存，重启软件后生效。');return
        if key=='separationModel' and value not in ('mel_bs','mel_roformer'):return
        if key=='noteMode':
            if value not in ['game','classic']:return
            if value=='game' and self.song and not self.game_notes_available:return
            self.settings[key]=value
            if self.series:self.apply_pitch_model()
            self.save();self.changed.emit();return
        if key=='pitchModel':
            if value not in PITCH_MODES:return
            if self.series and PITCH_MODES[value] not in self.series:
                self.feedback('这首歌曲还没有此模型的结果。');return
            self.settings[key]=value
            if self.series:self.apply_pitch_model()
            self.save();self.changed.emit();return
        if key=='beatsPerBar':
            if int(value) not in (3,4,6):return
            self.settings[key]=int(value);self.update_grid_phase();self.save();self.changed.emit();return
        if key=='theme' and value not in ['system','light','dark']:return
        self.settings[key]=value;self.show_blocks=self.settings['blocks'];self.show_curve=self.settings['curve'];self.save();self.changed.emit()
    @Slot(float)
    def setVolume(self,value):
        self.settings['volume']=float(np.clip(value,0,1))
        if self.settings['volume']>0:self.muted=False
        self.apply_audio()
        self.volume_save.start()
        self.changed.emit()
    @Slot(float)
    def setPianoVolume(self,value):
        self.settings['pianoVolume']=float(np.clip(value,0,1))
        if self.settings['pianoVolume']==0:self.release_piano_preview()
        if self.piano:self.piano.set_volume(self.settings['pianoVolume'])
        self.volume_save.start()
        self.changed.emit()

    @Slot()
    def flushVolume(self):
        if self.volume_save.isActive():
            self.save()

    @Slot()
    def toggleMute(self):self.muted=not self.muted;self.apply_audio();self.changed.emit()
    @Slot('QVariantList')
    def deleteSongs(self,indices):
        targets=sorted(set(int(i) for i in indices if 0<=int(i)<len(self.data['songs'])))
        if not targets:return
        self.remember_view()
        current=self.song;self.trash=[(i,self.data['songs'][i]) for i in targets]
        self.data['songs']=[s for i,s in enumerate(self.data['songs']) if i not in targets]
        if self.selected in targets:
            self.release_piano_preview()
            self.clear_transport()
            self.changing=True;self.player.stop();self.vocal_player.stop();self.player.setSource(QUrl());self.vocal_player.setSource(QUrl());self.audio_song=None;self.changing=False
            self.song=None;self.series={};self.notes=[];self.selected=-1;self.t=0.;self.loop=False;self.pending=None;self.buffer_seek=None;self.resume=False
            self.track_states={};self.active_track=DEFAULT_TRACK;self.visible_tracks=set()
            if self.data['songs']:self.selectSong(min(targets[0],len(self.data['songs'])-1))
        elif current:self.selected=next(i for i,s in enumerate(self.data['songs']) if s is current)
        self.data['last_song']=max(0,self.selected);self.save();self.contentChanged.emit();self.feedback('已移除 {count} 首歌曲，原文件保留。', count=len(targets))
    @Slot()
    def undoDelete(self):
        if not self.trash:return
        current=self.song
        for i,song in self.trash:
            existing=self.equivalent_song(song)
            if existing is None:
                self.data['songs'].insert(min(i,len(self.data['songs'])),song)
                continue
            existing['analysis_versions']=combined_versions(song, existing)
            if existing is not current and not self.song_view(existing) and self.song_view(song):
                self.save_view(existing,self.song_view(song))
        self.trash=[]
        if current:self.selected=next(i for i,s in enumerate(self.data['songs']) if s is current)
        else:self.selectSong(0)
        self.data['last_song']=max(0,self.selected);self.save();self.contentChanged.emit();self.feedback('已恢复歌曲。')

    def equivalent_song(self, song):
        key=source_key(song.get('source') or song['audio']['original'])
        return next((existing for existing in self.data['songs']
                     if source_key(existing.get('source') or existing['audio']['original'])==key
                     and same_recording(existing, song)), None)
    @Slot(float,float)
    def setLoopRange(self,a,b):
        if not self.song:return
        duration=self.song['duration'];self.loop_a=float(np.clip(a,0,max(0,duration-.25)));self.loop_b=float(np.clip(b,self.loop_a+.25,duration));self.loop_initialized=True;self.changed.emit()
    @Slot()
    def prepareLoop(self):
        if self.song and not self.loop_initialized:self.setLoopRange(self.t,self.t+10)
    @Slot(str)
    def markLoop(self,edge):
        if edge=='a':self.setLoopRange(self.t,max(self.t+1,self.loop_b))
        else:self.setLoopRange(min(self.loop_a,max(0,self.t-1)),self.t)
    def tick(self):
        if not self.song or self.changing or self.player.playbackState()!=QMediaPlayer.PlaybackState.PlayingState:return
        if self.presentation_pending:return
        if self.player.mediaStatus() in [QMediaPlayer.MediaStatus.StalledMedia,QMediaPlayer.MediaStatus.InvalidMedia,QMediaPlayer.MediaStatus.NoMedia,QMediaPlayer.MediaStatus.EndOfMedia]:return
        self.t=min(self.song['duration'],self.presentation.value(time.monotonic()))
        if not self.check_loop(round(self.t*1000)):self.frameChanged.emit()

    def clear_transport(self):
        self.transport_wanted=False
        self.loop_restart.stop()
        self._pause_mix()

    def check_loop(self, position, *, ended=False):
        if not self.song or not self.loop or not self.transport_wanted or self.changing:
            return False
        end=round(self.loop_b*1000)
        duration=self.player.duration()
        if ended:
            # Some backends report Stopped after EndOfMedia, during the same notification.
            self.loop_restart.start(0)
            return True
        if self.state_playing() and end<=position and (not duration or end<duration):
            self.seek(self.loop_a)
            return True
        return False

    def restart_loop(self):
        if self.loop and self.transport_wanted:
            self.seek(self.loop_a)
            if not self.state_playing():self.player.play()
    def update_presentation_timer(self):
        if not self.closing and self.presentation_visible and self.state_playing():self.timer.start()
        else:self.timer.stop()
    @Slot(bool)
    def setPresentationVisible(self,visible):
        self.presentation_visible=visible;self.update_presentation_timer()
        if self._preview is not None:
            self._preview.setPresentationVisible(visible)
        if visible:
            if self.state_playing():self.tick()
            else:self.frameChanged.emit()
        else:self.release_piano_preview()
    def playback_changed(self,state):
        if self._multi_audio():
            if state==QMediaPlayer.PlaybackState.PlayingState:
                self.transport_wanted=True
                self._play_mix()
            elif state==QMediaPlayer.PlaybackState.PausedState:
                self.clear_transport()
            else:
                self.clear_transport();self._stop_mix()
        elif state==QMediaPlayer.PlaybackState.PlayingState:
            self.transport_wanted=True
            if self.source != 'original' and self.active_track_audio():
                self.vocal_player.setPosition(self.player.position());self.vocal_player.play()
        elif state==QMediaPlayer.PlaybackState.PausedState:
            self.clear_transport();self.vocal_player.pause()
        else:self.vocal_player.stop()
        if not self.changing:
            self.presentation.reset(self.player.position()/1000,time.monotonic())
            self.t=self.player.position()/1000
            self.presentation_pending=state==QMediaPlayer.PlaybackState.PlayingState
        self.update_presentation_timer()
        self.changed.emit()

    @Slot(int)
    def selectSong(self,index):
        if not 0<=index<len(self.data['songs']):return
        if self.song is self.data['songs'][index]:return
        try:
            result = load_song_result(self.data['songs'][index])
        except RESULT_ERRORS:
            self.feedback('这份结果的文件不完整，请选择其他歌曲或重新分析。');return
        self.select_song(index, result)
        self.save()

    def select_song(self, index, result, *, keep_transport=False, resume=False):
        self.release_piano_preview()
        self.remember_view()
        if not keep_transport:
            self.clear_transport()
            self.changing=True;self.player.stop();self.vocal_player.stop();self.changing=False
        song=self.data['songs'][index]
        self.song=song;self.selected=index;self.compare=set();self.t=0.;self.loop=False;self.window_index=0
        self.note_onsets=None;self.game_notes_available=False;self.game_notes=[]
        self.mode_notes={};self.game_mode_notes={};self.prepared_primary=None
        self.curve_reliability={};self.loudness=(np.array([0.]),np.array([.5]))
        self.track_states=self._build_track_states(song)
        view=self.song_view(song)
        volumes=view.get('trackVolumes') or {}
        muted=view.get('trackMuted') or {}
        for key,state in self.track_states.items():
            if state.get('available'):
                state['volume']=float(np.clip(volumes.get(key,1.),0,1))
                state['muted']=bool(muted.get(key,False))
        active=view.get('activeTrack')
        if active not in self.track_states or not self.track_states[active].get('available'):
            active=next((key for key in TRACK_KEYS if self.track_states.get(key,{}).get('available')),DEFAULT_TRACK)
        self.active_track=active
        visible=view.get('visibleTracks')
        if isinstance(visible,list):
            self.visible_tracks={key for key in visible if self.track_states.get(key,{}).get('available')}
        else:
            self.visible_tracks={active}
        if not self.visible_tracks and self.track_states.get(active,{}).get('available'):
            self.visible_tracks={active}
        self.curve_paths={};self.series={};self.primary=None;self.notes=[]
        # Stale beats would make default_span() read the previous song's tempo.
        self.beat_times=None;self.beat_accent=None;self.bpm=None;self.auto_bpm=None;self.bpm_estimated=True;self.grid_phase=0
        beats_value = song if song.get('beats') else song.get('presentation',{})
        try:
            self.install_beats(beats_value)
        except RESULT_ERRORS:
            try:self.install_beats(song.get('presentation',{}))
            except RESULT_ERRORS:pass
        self._sync_active_track()
        self.apply_pitch_model()
        self.loop_a=0.;self.loop_b=min(10,song['duration']);self.loop_initialized=False;self.anchor_t=0.;self.clock_anchor.restart()
        self.data['last_song']=index;self.contentChanged.emit()
        self.message=''
        self.completed_song_id = None
        self.span=float(np.clip(view.get('span',self.default_span()),0,300));self.t=float(np.clip(view.get('position',0),0,song['duration']))
        self.detail_span=self.clamp_span(view.get('detailSpan',self.span or self.default_span()))
        if self.span:self.span=self.clamp_span(self.span)
        self.source = 'vocals' if song.get('tracks') else (view.get('source','vocals') if view.get('source','vocals') in song['audio'] else 'vocals')
        self.fitRange()
        if view.get('high',0)>view.get('low',0):self.low=float(view['low']);self.high=float(view['high'])
        self.setPitchWidth(self.high-self.low)
        self.readout_time=-1.;self.readout_pitch='—';self.preview_note=None
        self.presentation.reset(self.t,time.monotonic())
        self.load_audio(self.source, keep_transport=keep_transport, resume=resume)
        self.changed.emit()

    def _track_source(self, song):
        raw = song.get('tracks')
        if isinstance(raw, dict) and raw:
            return raw
        audio = song.get('audio', {})
        stages = song.get('stage_cache', {})
        digest = next((stages[key].get('content', {}).get('audio') for key in ('lead', 'vocals', 'decode')
                       if isinstance(stages.get(key), dict)), None)
        return {DEFAULT_TRACK: dict(id=DEFAULT_TRACK, audio=audio.get('vocals') or audio.get('original'),
                                    audio_sha256=digest, curves=song.get('curves', {}),
                                    notes=song.get('main_notes'), presentation=song.get('presentation'),
                                    stage_cache=stages)}

    def _build_track_states(self, song):
        source = self._track_source(song)
        states = {}
        for track_id in TRACK_KEYS:
            raw = source.get(track_id)
            if not isinstance(raw, dict):
                states[track_id] = dict(id=track_id, available=False, audio=None, audio_sha256=None,
                                        curves={}, series={}, primary=None, notes=[], notes_path=None,
                                        presentation=None, loudness=None, reliability=None,
                                        volume=1., muted=False, notes_busy=False, notes_error=None)
                continue
            curves = {key: str(path) for key, path in (raw.get('curves') or {}).items()
                      if path and Path(path).is_file()}
            state = dict(id=track_id, available=True, audio=raw.get('audio'), audio_sha256=raw.get('audio_sha256'),
                         curves=curves, series={}, primary=None, notes=[], notes_path=raw.get('notes'),
                         presentation=raw.get('presentation'), loudness=FLAT_LOUDNESS, reliability=None,
                         volume=1., muted=False,
                         notes_busy=any(job['song_id'] == song.get('song_id') and job['track_id'] == track_id
                                        for job in self.notes_processes.values()),
                         notes_error=None)
            if state['presentation']:
                self._load_presentation_state(state, state['presentation'])
            if not state['notes'] and state['notes_path'] and Path(state['notes_path']).is_file():
                try:
                    notes = json.loads(Path(state['notes_path']).read_text(encoding='utf-8'))['notes']
                    if isinstance(notes, list):
                        state['notes'] = notes
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            states[track_id] = state
        return states

    def _load_presentation_state(self, state, value):
        try:
            from vocalpitchlab.analysis.presentation_results import load
            notes, evidence, loudness = load(value)
        except RESULT_ERRORS:
            return False
        state['notes'] = notes; state['loudness'] = loudness; state['reliability'] = evidence
        state['presentation'] = value
        if value.get('notes'):
            state['notes_path'] = value['notes']
        return True

    def _ensure_state_series(self, state, key=None):
        if not state or not state.get('available') or not state.get('curves'):
            return None
        if key not in state.get('curves', {}):
            key = None
        if key is None:
            preferred = PITCH_MODES.get(self.settings.get('pitchModel'), 'rmvpe_tracked')
            key = preferred if preferred in state['curves'] else next(
                (item for item in ['rmvpe_tracked', 'rmvpe_vocals', 'tuned_vocals', 'crepe_full'] if item in state['curves']),
                next(iter(state['curves'])))
        if key not in state['series']:
            from vocalpitchlab.analysis.presentation_results import read_curve
            times, values, _ = read_curve(state['curves'][key])
            state['series'][key] = (times, values)
        return key

    def _sync_active_track(self):
        state = self.track_states.get(self.active_track)
        if not state or not state.get('available'):
            return
        key = self._ensure_state_series(state)
        self.curve_paths = state['curves']
        if key is None:
            self.series = {}; self.primary = None; self.notes = state.get('notes', [])
            self.loudness = state.get('loudness') or FLAT_LOUDNESS
            self.curve_reliability = {}
            return
        state['primary'] = key
        self.series = state['series']; self.primary = key; self.notes = state.get('notes', [])
        self.loudness = state.get('loudness') or FLAT_LOUDNESS
        self.curve_reliability = {key: state['reliability']} if state.get('reliability') is not None else {}
        self.prepared_primary = key if state.get('notes_path') and state.get('presentation') else None
        self.game_notes_available = bool(state.get('notes_path') and state.get('presentation'))
        try:self.vocal_boost = float(state.get('presentation', {}).get('gain', 1.)) if state.get('presentation') else 1.
        except (OSError, ValueError, TypeError):self.vocal_boost = 1.

    def track_color(self, track_id):
        dark, light = TRACK_COLORS.get(track_id, ('#8bc4ff', '#175b9f'))
        return dark if self.dark else light

    def tracks_need_notes(self):
        return any(state.get('available') and state.get('curves')
                   and not (state.get('notes_path') and state.get('presentation'))
                   and not state.get('notes_busy') and not state.get('notes_error')
                   for state in self.track_states.values())

    def track_rows(self):
        rows = []
        for track_id in TRACK_KEYS:
            state = self.track_states.get(track_id)
            if not state:
                continue
            available = bool(state.get('available'))
            has_notes = bool(state.get('notes_path') and state.get('presentation'))
            error = state.get('notes_error') or ''
            rows.append(dict(id=track_id, label=self.text(TRACK_LABELS[track_id]), color=self.track_color(track_id),
                             visible=track_id in self.visible_tracks, active=track_id == self.active_track,
                             available=available, hasCurves=bool(state.get('curves')),
                             hasNotes=has_notes, notesBusy=bool(state.get('notes_busy')),
                             notesError=error, needsNotes=available and bool(state.get('curves')) and not has_notes,
                             volume=float(state.get('volume', 1.)), muted=bool(state.get('muted', False)),
                             exporting=bool(self.stem_export),
                             status=self.text('提取中…') if state.get('notes_busy') else
                                    self.text('提取失败') if error else
                                    self.text('音符已就绪') if has_notes else
                                    self.text('仅音高曲线') if available and state.get('curves') else
                                    self.text('未分离')))
        return rows

    def plot_tracks(self):
        if not self.song:
            return []
        rows = []
        for track_id in TRACK_KEYS:
            if track_id not in self.visible_tracks:
                continue
            state = self.track_states.get(track_id)
            if not state or not state.get('available'):
                continue
            key = state.get('primary') if track_id == self.active_track else None
            key = self._ensure_state_series(state, key) if track_id == self.active_track else self._ensure_state_series(state)
            if key is None:
                continue
            times, values = state['series'][key]
            active = track_id == self.active_track
            rows.append(dict(id=track_id, color=self.track_color(track_id), active=active,
                             opacity=1. if active else .55, primary=key, series=(times, values),
                             notes=state.get('notes', []), loudness=state.get('loudness') or FLAT_LOUDNESS,
                             reliability=state.get('reliability')))
        rows.sort(key=lambda row: 1 if row['active'] else 0)
        return rows

    def active_track_audio(self):
        if not self.song:
            return None
        state = self.track_states.get(self.active_track)
        path = state.get('audio') if state else None
        return path or self.song.get('audio', {}).get('vocals')

    @Slot(str)
    def setActiveTrack(self, track_id):
        if not self.song or track_id not in self.track_states:
            return
        state = self.track_states[track_id]
        if not state.get('available'):
            self.feedback('该音轨尚未分离，请重新分析。');return
        if track_id == self.active_track:
            return
        self.active_track = track_id
        self._sync_active_track()
        self.apply_pitch_model()
        if self.source != 'original' and not self._multi_audio():
            path = self.active_track_audio()
            if path:
                self.swap_vocal_source(path)
        self.apply_audio()
        self.remember_view()
        self.readout_time = -1.; self.readout_pitch = '—'; self.revision += 1
        self.contentChanged.emit(); self.changed.emit()

    @Slot(str)
    def toggleTrackVisible(self, track_id):
        if not self.song or track_id not in self.track_states:
            return
        state = self.track_states[track_id]
        if not state.get('available'):
            self.feedback('该音轨尚未分离，请重新分析。');return
        if track_id in self.visible_tracks:
            self.visible_tracks.discard(track_id)
        else:
            self._ensure_state_series(state)
            self.visible_tracks.add(track_id)
        self.remember_view()
        self.changed.emit()

    @Slot(str, float)
    def setTrackVolume(self, track_id, value):
        if not self.song or track_id not in self.track_states:
            return
        state = self.track_states[track_id]
        if not state.get('available'):
            return
        state['volume'] = float(np.clip(value, 0, 1))
        if state['volume'] > 0:
            state['muted'] = False
        self.apply_audio()

    @Slot(str, float)
    def commitTrackVolume(self, track_id, value):
        # Persist and publish once on release; emitting per pixel recreates QML delegates mid-drag.
        self.setTrackVolume(track_id, value)
        if self.song:
            self.remember_view()
        self.changed.emit()

    @Slot(str)
    def toggleTrackMute(self, track_id):
        if not self.song or track_id not in self.track_states:
            return
        state = self.track_states[track_id]
        if not state.get('available'):
            return
        state['muted'] = not state.get('muted', False)
        self.apply_audio()
        self.remember_view()
        self.changed.emit()

    @Slot()
    def flushTrackSettings(self):
        if self.song:
            self.remember_view()

    @Slot(str)
    def extractTrackNotes(self, track_id):
        if not self.song or self.preview_owner is not None or track_id not in self.track_states:
            return
        state = self.track_states[track_id]
        if not state.get('available') or not state.get('curves'):
            self.feedback('该音轨尚未分离，请重新分析。');return
        if state.get('notes_busy') or any(job['song_id'] == self.song.get('song_id') and job['track_id'] == track_id
                                          for job in self.notes_processes.values()):
            return
        if state.get('notes_path') and state.get('presentation'):
            self.feedback('该音轨音符已就绪。');return
        folder = DATA_ROOT/'work'/'notes-jobs'; folder.mkdir(parents=True, exist_ok=True)
        key = uuid.uuid4().hex
        source = folder/(key+'-input.json'); target = folder/(key+'-result.json'); log = folder/(key+'.log')
        try:
            write_json(source, json.loads(json.dumps(self.song)))
        except (OSError, ValueError, TypeError):
            self.feedback('无法创建音符提取任务。');return
        process = QProcess(self); process.setWorkingDirectory(str(ROOT))
        process.setStandardOutputFile(str(log)); process.setStandardErrorFile(str(log).replace('.log', '-error.log'))
        process.finished.connect(lambda code, *args, job=key, proc=process: self.notes_finished(job, proc, code))
        process.errorOccurred.connect(lambda error, job=key, proc=process:
                                      self.notes_finished(job, proc, -1) if error == QProcess.ProcessError.FailedToStart else None)
        self.notes_processes[key] = dict(process=process, song_id=self.song.get('song_id'), track_id=track_id,
                                         audio_sha256=state.get('audio_sha256'), target=str(target))
        state['notes_busy'] = True; state['notes_error'] = None
        process.start(worker_python(), ['-u', str(ROOT/'main.py'), '--track-notes', '--song-file', str(source),
                                        '--track', track_id, '--result-file', str(target)])
        self.update_cache_access(); self.changed.emit()

    @Slot(str)
    def retryTrackNotes(self, track_id):
        state = self.track_states.get(track_id)
        if state:
            state['notes_error'] = None
        self.extractTrackNotes(track_id)

    def notes_finished(self, key, process, code):
        info = self.notes_processes.pop(key, None)
        process.deleteLater()
        if not info:
            return
        song = next((item for item in self.data['songs'] if item.get('song_id') == info['song_id']), None)
        state = self.track_states.get(info['track_id']) if self.song is song else None
        if state is not None:
            state['notes_busy'] = False
        self.update_cache_access()
        if self.closing:
            return
        patch = None
        target = Path(info['target'])
        if target.is_file():
            try:
                patch = json.loads(target.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                patch = None
        if not patch or patch.get('failed') or code != 0 or not patch.get('notes') or not patch.get('presentation'):
            error = (patch or {}).get('error') or '音符提取失败，请重试。'
            if state is not None:
                state['notes_error'] = error
                if self.song is song:self.feedback(error)
            self.changed.emit(); return
        if song is None or (patch.get('audio_sha256') and info.get('audio_sha256') and patch['audio_sha256'] != info['audio_sha256']):
            self.changed.emit(); return
        if song.get('tracks') and info['track_id'] in song['tracks']:
            track = song['tracks'][info['track_id']]
            track['notes'] = patch['notes']; track['presentation'] = patch['presentation']
            track['status'] = 'notes'; track['error'] = None
            track.setdefault('stage_cache', {})['game'] = patch.get('game')
        if info['track_id'] == DEFAULT_TRACK:
            song['presentation'] = patch['presentation']; song['main_notes'] = patch['notes']
        if self.song is song and state is not None:
            state['notes_path'] = patch['notes']; state['presentation'] = patch['presentation']
            self._load_presentation_state(state, patch['presentation'])
            if info['track_id'] == self.active_track:
                self._sync_active_track(); self.apply_pitch_model()
            self.contentChanged.emit(); self.changed.emit()
        self.save()
        self.feedback('{track}音符已就绪。', track=self.text(TRACK_LABELS[info['track_id']]))

    def install_presentation(self,value):
        from vocalpitchlab.analysis.presentation_results import load
        notes,evidence,loudness=load(value)
        primary=value['primary']
        if primary not in self.series:raise ValueError('Missing primary curve')
        if len(evidence[0])!=len(self.series[primary][0]) or not np.allclose(evidence[0],self.series[primary][0],atol=1e-6):
            raise ValueError('Presentation no longer matches curve')
        self.prepared_primary=primary;self.mode_notes[primary]=notes
        self.curve_reliability[primary]=evidence;self.loudness=loudness
        self.game_notes_available=value.get('game_available',False)
        self.game_mode_notes[primary]=notes
        self.vocal_boost=float(value.get('gain',1.))
        self.install_beats(value)

    def install_beats(self,value):
        from vocalpitchlab.analysis.presentation_results import load_beats
        times,accent,bpm=load_beats(value)
        override=self.song.get('bpm_override') if self.song else None
        self.beat_accent=accent
        self.auto_bpm=float(bpm) if bpm else None
        # A manual tempo wins and switches the grid to uniform spacing.
        self.beat_times=None if override else times
        self.bpm=float(override) if override else float(bpm or 120.)
        self.bpm_estimated=not bool(override or bpm)
        self.update_grid_phase()

    def update_grid_phase(self):
        bars=max(1,int(self.settings.get('beatsPerBar',4)))
        offset=int(self.song.get('bar_offset',0)) if self.song else 0
        self.grid_phase=(bar_phase(self.beat_accent,bars)+offset)%bars

    def bar_seconds(self):
        # Measure the real beat gap when available so barsVisible matches the
        # lines actually drawn; the ACF tempo and the DP grid differ slightly.
        period=beat_period(getattr(self,'beat_times',None),self.bpm)
        return int(self.settings.get('beatsPerBar',4))*period if period>0 else 0.

    def default_span(self):
        seconds=self.bar_seconds()*4
        return self.clamp_span(seconds) if seconds>0 else 20.

    @Slot(float)
    def setBpm(self,value):
        if not self.song:return
        bpm=float(np.clip(value,40.,240.))
        if abs(bpm-float(self.bpm or 0.))<1e-6:return
        self.song['bpm_override']=bpm
        # Keep the manual tempo and the real beats from disagreeing on screen.
        self.bpm=bpm;self.bpm_estimated=False;self.beat_times=None
        self.update_grid_phase();self.save();self.changed.emit()

    @Slot()
    def resetBpm(self):
        if not self.song or 'bpm_override' not in self.song:return
        self.song.pop('bpm_override',None)
        self.install_beats(self.song.get('presentation',{}))
        self.save();self.changed.emit()

    @Slot(int)
    def shiftBarOffset(self,steps):
        if not self.song:return
        # Keep the raw offset so the panel shows -1, -2 rather than wrapping to 3.
        offset=int(self.song.get('bar_offset',0))+int(steps)
        if offset:self.song['bar_offset']=offset
        else:self.song.pop('bar_offset',None)
        self.update_grid_phase();self.save();self.changed.emit()

    def queue_presentation(self,song,native_curve):
        token=(song['song_id'],song['audio']['vocals'],native_curve)
        if self.presentation_active and self.presentation_active[0]==token:return
        if any(t==token for t,_ in self.presentation_queue):return
        self.presentation_queue.append((token,json.loads(json.dumps(song))))
        self.start_presentation()

    def start_presentation(self):
        if self.cache_task and self.cache_task.confirmed:return
        if self.closing or self.presentation_process or not self.presentation_queue:return
        token,song=self.presentation_queue.pop(0);self.presentation_active=(token,song)
        self.feedback('正在更新节拍…')
        folder=DATA_ROOT/'work'/'presentation-jobs';folder.mkdir(parents=True,exist_ok=True)
        job=uuid.uuid4().hex;source=folder/(job+'-input.json');target=folder/(job+'-result.json')
        write_json(source,song)
        process=QProcess(self);self.presentation_process=process
        process.setWorkingDirectory(str(ROOT))
        process.setStandardOutputFile(str(folder/(job+'.log')))
        process.setStandardErrorFile(str(folder/(job+'-error.log')))
        process.finished.connect(lambda code,*args:self.presentation_finished(process,token,target,code))
        process.errorOccurred.connect(lambda e:self.presentation_finished(process,token,target,-1) if e==QProcess.ProcessError.FailedToStart else None)
        process.start(worker_python(),['-u',str(ROOT/'main.py'),'--presentation','--song-file',str(source),'--result-file',str(target)])

    def presentation_finished(self,process,token,target,code):
        if self.presentation_process is not process:return
        self.presentation_process=None;self.presentation_active=None;process.deleteLater()
        self.update_cache_access()
        if not self.closing and code==0:
            song=next((s for s in self.data['songs'] if
                       (s['song_id'],s['audio']['vocals'],s['curves'].get('rmvpe_tracked'))==token),None)
            if song:
                try:
                    from vocalpitchlab.analysis.presentation_results import load
                    value=json.loads(target.read_text(encoding='utf-8'));load(value)
                    if self.song is song:
                        self.install_presentation(value);self.apply_pitch_model();self.apply_audio()
                    song['presentation']=value;song['main_notes']=value['notes']
                    self.save();self.feedback('节拍已更新。')
                except (OSError,ValueError,KeyError,TypeError):
                    if self.song is song:self.feedback('音符整理未完成，暂时显示原有结果。')
        elif not self.closing and self.song and self.song['song_id']==token[0]:
            self.feedback('音符整理未完成，暂时显示原有结果。')
        self.start_presentation()

    def ensure_series(self,key):
        if key not in self.series and key in getattr(self,'curve_paths',{}):
            from vocalpitchlab.analysis.presentation_results import read_curve
            times,values,_=read_curve(self.curve_paths[key])
            self.series[key]=(times,values)

    def apply_pitch_model(self):
        if self.song and self.track_states:
            state=self.track_states.get(self.active_track)
            if not state or not state.get('available'):
                self.series={};self.notes=[];self.primary=None;self.contentChanged.emit();self.changed.emit();return
            key=self._ensure_state_series(state,PITCH_MODES.get(self.settings['pitchModel'],'rmvpe_tracked'))
            if key is None:key=self._ensure_state_series(state)
            if key is None:
                self.series={};self.notes=state.get('notes',[]);self.primary=None;return
            state['primary']=key
            self.series=state['series'];self.curve_paths=state['curves'];self.primary=key
            self.notes=state.get('notes',[]);self.compare=set()
            self.loudness=state.get('loudness') or FLAT_LOUDNESS
            self.curve_reliability={key:state['reliability']} if state.get('reliability') is not None else {}
            has_notes=bool(state.get('notes_path') and state.get('presentation'))
            self.prepared_primary=key if has_notes else None;self.game_notes_available=has_notes
            self.readout_time=-1.;self.readout_pitch='—';self.revision+=1
            self.contentChanged.emit();self.changed.emit();return
        key=PITCH_MODES.get(self.settings['pitchModel'],'rmvpe_tracked')
        self.ensure_series(key)
        if key not in self.series:key=next(k for k in ['rmvpe_tracked','rmvpe_vocals','tuned_vocals','crepe_full'] if k in self.series)
        if key not in self.mode_notes:
            # Only explicit legacy/experimental modes compute on demand.
            from vocalpitchlab.analysis.main_notes import extract
            self.mode_notes[key]=extract(*self.series[key],onset_times=self.note_onsets)
        self.primary=key;self.notes=self.mode_notes[key];self.compare=set()
        if self.settings['noteMode']=='game' and key in self.game_mode_notes:
            self.notes=self.game_mode_notes[key]
        self.readout_time=-1.;self.readout_pitch='—';self.revision+=1
        self.contentChanged.emit();self.changed.emit()

    def x_range(self):
        if self.drag_view is not None:return self.drag_view
        duration=self.song['duration'] if self.song else 20
        width=duration if self.span==0 else min(self.span,duration)
        left=max(0,min(self.t-width*.5,duration-width));return left,left+max(.01,width)
    @Slot()
    def fitRange(self,notify=True):
        if not self.song or not self.series or self.primary not in self.series:return
        previous=(self.low,self.high)
        a,b=self.x_range();times,values=self.series[self.primary];start=np.searchsorted(times,a);end=np.searchsorted(times,b,side='right');v=values[start:end];v=v[np.isfinite(v)]
        if not len(v):v=values[np.isfinite(values)]
        if len(v):
            self.low=math.floor(float(v.min()))-2;self.high=math.ceil(float(v.max()))+2
            if self.high-self.low<12:
                middle=(self.high+self.low)/2;self.low=middle-6;self.high=middle+6
        if notify or previous!=(self.low,self.high):self.changed.emit()
    @Slot(bool)
    def setAutoRange(self,on):self.auto=on;self.fitRange() if on else self.changed.emit()
    @Slot(float)
    def pitchZoom(self,factor):
        self.setPitchWidth((self.high-self.low)*factor)
    @Slot(float)
    def pitchMove(self,delta):self.setPitchCenter((self.low+self.high)/2+delta)
    @Slot(float)
    def setPitchWidth(self,width):
        self.set_pitch_window((self.low+self.high)/2, width)
    @Slot(float)
    def setPitchCenter(self,center):
        self.set_pitch_window(center, self.high-self.low)

    def set_pitch_window(self, center, width):
        width = float(np.clip(width, 8, MAX_PITCH_SPAN))
        center = float(np.clip(center, width/2, 127-width/2))
        self.auto = False
        self.low, self.high = center-width/2, center+width/2
        self.changed.emit()

    def clamp_span(self,value):
        maximum=min(300.,self.song['duration']) if self.song else 300.
        return float(np.clip(value,min(3.,maximum),maximum))
    @Slot(float)
    def setSpan(self,value):
        self.auto=False
        if value==0:
            if self.span:self.detail_span=self.span
            self.span=0.
        else:self.span=self.clamp_span(value);self.detail_span=self.span
        self.changed.emit()
    @Slot()
    def adaptPitchRange(self):
        if not self.song or not self.series:return
        times,values=self.series[self.primary]
        mask=(times>=self.t)&np.isfinite(values)&(values>=0)&(values<=127)
        # Use most of the remaining performance, rather than a transient frame.
        pitches=values[mask]
        if len(pitches)<30:pitches=values[np.isfinite(values)&(values>=0)&(values<=127)]
        if not len(pitches):return
        self.fit_pitch_bounds(*np.quantile(pitches, [.05, .95]))

    @Slot()
    def fitFullPitchRange(self):
        if not self.song:
            return
        # Short excursions and transcribed notes can lie outside the main vocal register.
        pitches = [n['midi'] for n in self.notes if 0 <= n['midi'] <= 127]
        if self.series:
            values = self.series[self.primary][1]
            curve = values[(values >= 0) & (values <= 127)]
            if len(curve):
                pitches.extend((curve.min(), curve.max()))
        if pitches:
            self.fit_pitch_bounds(min(pitches), max(pitches))

    def fit_pitch_bounds(self, low, high):
        bottom, top = math.floor(low)-2, math.ceil(high)+2
        self.set_pitch_window((bottom+top)/2, max(12, top-bottom))

    @Slot()
    def toggleOverview(self):self.setSpan(getattr(self,'detail_span',self.default_span()) if self.span==0 else 0.)
    @Slot(str,int)
    def adjustView(self,kind,steps):
        if not self.song:return
        if kind=='time':
            value=self.span or min(300.,self.song['duration'])
            for _ in range(abs(steps)):
                step=.5 if value<=10 else 1. if value<=30 else 5.
                value=self.clamp_span(value+step*(1 if steps>0 else -1))
            self.setSpan(value)
        elif kind=='width':self.setPitchWidth(self.high-self.low+steps)
        elif kind=='center':self.pitchMove(steps)
    @Slot(bool)
    def showBlocks(self,on):self.show_blocks=on;self.changed.emit()
    @Slot(bool)
    def showCurve(self,on):self.show_curve=on;self.changed.emit()
    @Slot(str,bool)
    def compareModel(self,key,on):
        if on:self.ensure_series(key)
        if key in self.series:self.compare.add(key) if on else self.compare.discard(key)
        self.changed.emit()
    @Slot(float,int)
    def wheel(self,steps,modifiers):
        mods=Qt.KeyboardModifier(modifiers)
        if mods & Qt.KeyboardModifier.ControlModifier:
            self.setSpan(float(np.clip((self.span or (self.song['duration'] if self.song else 20))*1.2**(-steps),3,300)))
        elif mods & Qt.KeyboardModifier.AltModifier:self.pitchZoom(1.15**(-steps))
        elif mods & Qt.KeyboardModifier.ShiftModifier:self.pitchMove(steps*2)
        else:self.loop=False;self.seek(self.t-steps*.5)

    @Slot()
    def togglePlay(self):
        if not self.song:return
        if self.state_playing() or self.loop_restart.isActive():
            self.clear_transport();self.player.pause()
        else:
            if self.preview_owner is not None and self.preview_owner.state_playing():
                owner = self.preview_owner
                owner.resume_song_id = owner.song['song_id']
                owner.togglePlay()
            if self.loop and not self.loop_a<=self.t<self.loop_b:self.seek(self.loop_a)
            self.presentation.reset(self.t,time.monotonic());self.player.play()
    @Slot(float)
    def seek(self,seconds):
        if not self.song:return
        self.loop_restart.stop()
        value=round(float(np.clip(seconds,0,self.song['duration']))*1000);self.revision+=1
        if self.pending is not None:self.pending=value
        if self.buffer_seek is not None:self.buffer_seek=value
        self.player.setPosition(value);self.position(value,True)
        if self._multi_audio():self._sync_mix_position(value)
        else:self.vocal_player.setPosition(value)
        self.readout_time=-1.
    def position(self,ms,force=False):
        if self.changing:return
        audio_t=ms/1000
        playing=self.state_playing()
        if force or self.player.playbackState()!=QMediaPlayer.PlaybackState.PlayingState:
            self.presentation.reset(audio_t,time.monotonic());self.t=audio_t
        elif self.presentation_pending:
            self.presentation.reset(audio_t,time.monotonic());self.t=audio_t;self.presentation_pending=False
        else:self.t=self.presentation.feed(audio_t,time.monotonic())
        if not force and self.check_loop(ms):return
        if self.auto:self.fitRange(notify=False)
        if force or not playing:self.frameChanged.emit()
    @Slot(str)
    def setSource(self,source):
        if self.preview_owner is not None and source in ('vocals', 'full'):
            if not self.song or self.active_separation == 'original':
                return
            path = self.song.get('full_vocals') if source == 'full' else self.active_track_audio()
            if not path:
                return
            if self.vocal_player.source() != QUrl.fromLocalFile(path):
                self.swap_vocal_source(path)
            self.load_audio(source)
            self.remember_view()
            return
        if source not in ('original', 'vocals'):
            return
        self.source = source
        if self._multi_audio():
            self.apply_audio()
            if self.state_playing() and source != 'original': self._play_mix()
            self.remember_view(); self.changed.emit(); return
        if self.song and self.audio_song is self.song:
            path = self.active_track_audio() if source == 'vocals' else None
            target = QUrl.fromLocalFile(path) if path else QUrl()
            if self.vocal_player.source() != target:
                self.swap_vocal_source(path)
            self.apply_audio(); self.remember_view(); self.changed.emit()
        else:
            self.load_audio(source)
            self.remember_view()

    def load_audio(self, source, *, keep_transport=False, resume=False):
        self.source='original' if self.active_separation=='original' else source
        if not self.song:return
        if self.audio_song is self.song:
            self.apply_audio();self.changed.emit();return
        self.audio_song=self.song
        if self._multi_audio():
            if keep_transport:
                self.t=self.player.position()/1000
                self.presentation.reset(self.t,time.monotonic())
            self.revision+=1
            if not keep_transport:
                self.pending=round(self.t*1000);self.buffer_seek=self.pending;self.resume=resume
            self.changing=True
            self.player.stop();self.vocal_player.stop();self.vocal_player.setSource(QUrl())
            self._load_mix_sources(round(self.t*1000))
            self.player.setSource(QUrl.fromLocalFile(self.song['audio']['original']))
            self.apply_audio();self.changing=False;self.changed.emit()
            self.media(self.player.mediaStatus())
            if self.player.mediaStatus() in (QMediaPlayer.MediaStatus.LoadedMedia,QMediaPlayer.MediaStatus.BufferedMedia):
                self._pump_mix_load()
            return
        if self.mix_players:
            self.mix_load_queue=[];self.mix_loading=None
            self._stop_mix()
            for player in self.mix_players.values():player.setSource(QUrl())
        vocal_path = self.active_track_audio() if self.source != 'original' else None
        try:
            state=self.track_states.get(self.active_track,{})
            self.vocal_boost=float((state.get('presentation') or {}).get('gain',1.))
        except (OSError,ValueError,RuntimeError,TypeError):self.vocal_boost=1.
        if keep_transport:
            self.t=self.player.position()/1000
            self.presentation.reset(self.t,time.monotonic())
            self.swap_vocal_source(vocal_path)
            self.apply_audio();self.changed.emit();return
        self.revision+=1;self.pending=round(self.t*1000);self.buffer_seek=self.pending;self.resume=resume;self.changing=True
        self.player.stop();self.vocal_player.stop()
        self.vocal_pending=bool(vocal_path);self.vocal_buffer_pending=False
        self.vocal_player.setSource(QUrl.fromLocalFile(vocal_path) if vocal_path else QUrl())
        self.player.setSource(QUrl.fromLocalFile(self.song['audio']['original']));self.apply_audio();self.changing=False;self.changed.emit()
        self.media(self.player.mediaStatus())
        self.vocal_ready(self.vocal_player.mediaStatus())
    def swap_vocal_source(self,path):
        # Keep the original player as the uninterrupted transport clock.
        # Reload only the vocal source; vocal_ready rejoins the live position.
        self.vocal_pending=bool(path)
        self.vocal_buffer_pending=bool(path)
        self.vocal_player.stop()
        self.vocal_player.setSource(QUrl.fromLocalFile(path) if path else QUrl())
        self.vocal_ready(self.vocal_player.mediaStatus())
    def media(self,status):
        if self.changing:return
        if status==QMediaPlayer.MediaStatus.EndOfMedia:
            if not self.check_loop(self.player.duration(), ended=True):self.clear_transport()
            return
        if status in (QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.InvalidMedia):
            self.clear_transport()
        if status in [QMediaPlayer.MediaStatus.LoadedMedia,QMediaPlayer.MediaStatus.BufferedMedia] and self.pending is not None:
            position=self.pending;self.pending=None;self.player.setPosition(position)
            if self._multi_audio():
                self._sync_mix_position(position)
                self._pump_mix_load()
            else:self.vocal_player.setPosition(position)
            if self.resume:self.player.play()
        if (self._multi_audio() and status in (QMediaPlayer.MediaStatus.LoadedMedia,QMediaPlayer.MediaStatus.BufferedMedia)
                and self.mix_load_queue and not self.mix_loading):
            self._pump_mix_load()
        if status==QMediaPlayer.MediaStatus.BufferedMedia and self.buffer_seek is not None:
            pos=self.buffer_seek;self.buffer_seek=None;revision=self.revision
            QTimer.singleShot(50,self,lambda:self.player.setPosition(pos) if revision==self.revision else None)
            if self._multi_audio():self._sync_mix_position(pos)
    @Slot(int)
    def selectWindow(self,index):self.window_index=index;self.changed.emit()
    @Slot()
    def jumpWindow(self):
        if self.windows:self.seek(self.windows[self.window_index]['start'])
    @Slot(bool)
    def setLoop(self,on):
        self.loop=on
        if not on:
            if self.loop_restart.isActive():self.clear_transport()
        if on and self.song and not self.loop_a<=self.t<self.loop_b:self.seek(self.loop_a)
        self.changed.emit()
    @Slot(str)
    def exportNotes(self,url):
        if not self.song:return
        try:
            from vocalpitchlab.analysis.main_notes import export_notes
            export_notes(local_path(url),self.notes);self.feedback('音符列表已导出。')
        except Exception:self.feedback('导出失败，请选择可写入的文件位置。')

    @Slot(result='QVariantList')
    def stemExportOptions(self):
        tracks = self.stem_tracks(self.song)
        self.stem_options = (self.song, tracks)
        return list(tracks)

    def stem_tracks(self, song):
        from vocalpitchlab.audio.stem_export import stem_sources
        try:
            tracks = stem_sources(song) if song else {}
        except (OSError, ValueError, RuntimeError):
            tracks = {}
        if not tracks:
            self.feedback('没有可导出的分离音轨。')
        return tracks

    def job_stems(self, job):
        return job.get('stems') or (self.early_vocals if job is self.active else None)

    @Property(QObject, notify=previewChanged)
    def preview(self):
        return self._preview

    @Slot(str, result=bool)
    def openPreview(self, key):
        job = self.presented_job()
        if not job or job['id'] != key or self._preview is not None:
            return False
        song = (self.ready_curve if job is self.active else None) or self.job_stems(job)
        if not song:
            return False
        try:
            result = load_song_result(song) if song.get('curves') else None
            if result is None and not all(Path(path).is_file() for path in song['audio'].values()):
                raise FileNotFoundError('Preview audio unavailable')
        except RESULT_ERRORS:
            self.feedback('这份结果的文件不完整，请选择其他歌曲或重新分析。')
            return False
        self.preview_job = job
        self._preview = Controller(self.folder, bootstrap=False, preview_of=self)
        self._preview.muted = self.muted
        self._preview.presentation_visible = self.presentation_visible
        self._preview.attach_preview(song, result)
        self.previewChanged.emit()
        self.changed.emit()
        return True

    def attach_preview(self, song, result=None):
        # Keep the preview's clock and selected audio when later stages arrive.
        if self.song is None:
            self.song = dict(song, name=Path(self.preview_owner.preview_job['source']).name)
            self.load_audio('vocals')
        else:
            # Pending audio callbacks use the song object to identify the current transport.
            self.song.update(song, name=self.song['name'])
            if self.source == 'vocals' and self.song.get('full_vocals') and self.vocal_player.source() == QUrl.fromLocalFile(self.song['full_vocals']):
                self.source = 'full'
        if result is not None:
            initial_curve = not self.series
            self.curve_paths, self.primary, self.series, self.notes = result
            self.show_curve = True
            self.readout_time = -1.
            if initial_curve:
                self.fitRange()
            self.contentChanged.emit()
        self.changed.emit()

    @Slot()
    def closePreview(self):
        viewer = self._preview
        if viewer is None:
            return
        self._preview = self.preview_job = None
        self.previewChanged.emit()
        viewer.shutdown()
        viewer.deleteLater()
        if not self.closing and self.song and self.resume_song_id == self.song['song_id'] and not self.state_playing():
            self.togglePlay()
        self.resume_song_id = None
        self.changed.emit()

    def publish_preview(self, kind, event):
        job = self.active
        expected = job['id'] if self.reusable_worker else None
        if event['id'] != expected:
            return
        song = event['song' if kind == 'VPL_CURVE_READY' else 'stems']
        mode = job.get('separation', 'htdemucs')
        if kind == 'VPL_VOCALS_READY':
            if mode != 'mel_bs' or song['algorithm']['separation'] != 'mel_roformer':
                return
            self.early_vocals = song
        elif song['algorithm']['separation'] != mode:
            return
        elif kind == 'VPL_CURVE_READY':
            if job.get('stems_only') or not song['curves'].get('rmvpe_tracked'):
                return
            if job.get('stems', {}).get('full_vocals'):
                song['full_vocals'] = job['stems']['full_vocals']
            self.ready_curve = song
        else:
            self.early_vocals = None
            job['stems'] = song
            self.save()
        if self.preview_job is job:
            try:
                result = load_song_result(song) if kind == 'VPL_CURVE_READY' else None
                self._preview.attach_preview(song, result)
            except RESULT_ERRORS:
                self.closePreview()
                self.feedback('这份结果的文件不完整，请选择其他歌曲或重新分析。')
        if kind != 'VPL_CURVE_READY':
            self.localizedContentChanged.emit()
        self.changed.emit()

    def ready_job(self, key):
        return next((job for job in self.data['jobs'] if job['id']==key and job.get('stems')), None)

    def exportable_job_stems(self, key):
        if self.active and self.active['id'] == key:
            return self.job_stems(self.active)
        job = self.ready_job(key)
        return job['stems'] if job else None

    @Slot(str, result='QVariantList')
    def jobStemExportOptions(self, key):
        song = self.exportable_job_stems(key)
        tracks = self.stem_tracks(song)
        # The job can reach the next stage while its export menu is open.
        self.job_stem_options = (key, song, tracks)
        return list(tracks)

    @Slot(str, str, result=QUrl)
    def prepareJobStemExport(self, key, track):
        saved, self.job_stem_options = self.job_stem_options, None
        if saved and saved[0] == key and track in saved[2]:
            return self.prepare_stem_export(saved[1], saved[2], track)
        song = self.exportable_job_stems(key)
        if song:
            return self.prepare_stem_export(song, self.stem_tracks(song), track)
        self.feedback('没有可导出的分离音轨。')
        return QUrl()

    @Slot(str, result=QUrl)
    def prepareTrackExport(self, track_id):
        if self.closing or self.stem_export or self.stem_export_request:
            return QUrl()
        state = self.track_states.get(track_id)
        if not self.song or not state or not state.get('available') or not state.get('audio'):
            self.feedback('没有可导出的分离音轨。'); return QUrl()
        source = Path(state['audio'])
        if not source.is_file():
            self.feedback('音轨文件不存在，无法导出。'); return QUrl()
        self.stem_export_request = (self.song, (source,), {track_id: (source,)})
        music = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MusicLocation)
        folder = Path(music) if music and Path(music).is_dir() else Path.home()
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', self.song.get('name', ''))[:120].strip(' .')
        return QUrl.fromLocalFile(str(folder / f'{name or "audio"}-{track_id}.wav'))

    @Slot(str, result=QUrl)
    def prepareStemExport(self, track):
        song, tracks = self.stem_options
        if not song or song is not self.song:
            self.feedback('歌曲已切换，请重新选择音轨。')
            return QUrl()
        return self.prepare_stem_export(song, tracks, track)

    def prepare_stem_export(self, song, tracks, track):
        if self.closing or self.stem_export or self.stem_export_request:
            return QUrl()
        if track not in tracks:
            self.feedback('没有可导出的分离音轨。')
            return QUrl()
        self.stem_export_request = (song, tracks[track], tracks)
        music = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MusicLocation)
        folder = Path(music) if music and Path(music).is_dir() else Path.home()
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', song['name'])[:120].strip(' .')
        return QUrl.fromLocalFile(str(folder / f'{name or "audio"}-{track}.wav'))

    @Slot()
    def discardStemExport(self):
        self.stem_export_request = None

    @Slot(QUrl)
    def exportStem(self, url):
        request, self.stem_export_request = self.stem_export_request, None
        if not request or not url.isLocalFile() or self.stem_export or self.closing:
            return
        song, sources, tracks = request
        protected = {str(path) for inputs in tracks.values() for path in inputs if isinstance(path, Path)}
        songs = [song, *self.data['songs'], *(removed for _, removed in self.trash),
                 *(job['stems'] for job in self.data['jobs'] if job.get('stems'))]
        for entry in songs:
            for result in (entry, *entry.get('analysis_versions', {}).values()):
                audio = result.get('audio', {})
                protected.update(filter(None, (*audio.values(), result.get('source'), result.get('full_vocals'))))
                if audio.get('vocals') and result.get('algorithm', {}).get('pipeline') == 'lead-default-v1':
                    protected.add(str(Path(audio['vocals']).with_name('all-vocals.wav')))
        if self.early_vocals:
            protected.update(self.early_vocals['audio'].values())
        protected.update(job['source'] for job in self.data['jobs'] if job.get('source'))
        self.stem_export = StemExport(Path(url.toLocalFile()), sources, protected, self)
        self.stem_export.finished.connect(self.stem_export_finished)
        self.stem_export.start()
        self.feedback('')

    @Slot()
    def stem_export_finished(self):
        worker, self.stem_export = self.stem_export, None
        worker.deleteLater()
        if not self.closing:
            self.feedback(worker.message)

    @Slot(str)
    def saveRemark(self,text):
        if not self.song:return
        p=self.folder/'listening-notes.json';rows=json.loads(p.read_text(encoding='utf-8')) if p.exists() else []
        rows.append(dict(song=self.song['name'],seconds=self.t,audio=self.source,comment=text));write_json(p,rows);self.feedback('已保存此刻的试听备注。')
    @Slot(str)
    def importSaved(self,url):
        if self.cache_task and self.cache_task.confirmed:
            self.feedback('正在清理缓存，请稍后导入。')
            return
        try:
            songs=json.loads(local_path(url).read_text(encoding='utf-8'))['songs']
            for s in songs:
                for p in list(s['audio'].values())+list(s['curves'].values()):
                    if not Path(p).is_file():raise ValueError('missing')
            known={s['audio']['original'] for s in self.data['songs']}
            for s in songs:
                if s['audio']['original'] not in known:
                    s['song_id']=uuid.uuid4().hex
                    self.data['songs'].append(s);known.add(s['audio']['original'])
            self.save();self.contentChanged.emit()
            if self.data['songs']:self.selectSong(len(self.data['songs'])-1)
        except Exception:self.feedback('无法打开结果，请保留 index.json 引用的音频及分析文件。')

    @Slot(str)
    def enqueue(self,url):
        self.enqueueBatch([url])

    @Slot('QVariantList')
    @Slot('QVariantList', bool)
    def enqueueBatch(self, urls, stems_only=False):
        if self.cache_task and self.cache_task.confirmed:
            self.feedback('正在清理缓存，请稍后导入。')
            return
        if stems_only and self.default_separation == 'original':
            self.feedback('请先开启人声或和声分离。');return
        paths = []
        message = None
        for url in urls:
            try:
                path = local_path(url).resolve()
                if path.suffix.lower() not in FORMATS or not path.is_file():
                    message = '请选择支持的音频或视频文件。'
                    continue
                paths.append(path)
            except OSError:
                message = '无法读取文件，请检查权限或文件是否仍存在。'
        if not paths:
            if message:self.feedback(message)
            return
        self.pending_imports.append((paths, stems_only, self.default_separation, message))
        self.start_imports()

    def start_imports(self, hashes=None):
        # A running analysis can add another matching song while a large file is being checked.
        if hashes is None:
            hashes = {}
        while self.pending_imports and self.import_hashes is None:
            paths, stems_only, separation, _ = self.pending_imports[0]
            known = defaultdict(lambda: defaultdict(dict))
            requested = {source_key(path) for path in paths if path not in hashes}
            existing = list(self.data['songs'])
            if stems_only:
                existing.extend(dict(j['stems'], source=j['source']) for j in self.data['jobs']
                                if j['state']=='stems_ready' and j['separation']==separation and j.get('stems'))
            for song in existing:
                key = source_key(song.get('source'))
                if key in requested and song.get('source_sha256'):
                    tracks = known[key][song['source_sha256']]
                    tracks.update((p, h) for p, h in audio_files(song) if h)
            matches = [p for p in dict.fromkeys(paths) if p not in hashes and source_key(p) in known]
            if matches:
                self.import_hashes = ImportHashes(matches, hashes, known, self)
                self.import_hashes.finished.connect(self.hashes_ready)
                if not hashes:
                    self.feedback('正在检查重复文件…')
                self.import_hashes.start()
                return
            if self.message == '正在检查重复文件…':
                self.feedback('')
            self.add_imports(hashes)
            hashes = {}

    @Slot()
    def hashes_ready(self):
        worker, self.import_hashes = self.import_hashes, None
        worker.deleteLater()
        if not self.closing:
            self.start_imports(worker.results)

    def add_imports(self, hashes):
        paths, stems_only, separation, message = self.pending_imports.popleft()
        songs, jobs = defaultdict(list), defaultdict(list)
        for song in self.data['songs']:
            if song.get('source'):songs[source_key(song['source'])].append(song)
        for job in self.data['jobs']:
            jobs[source_key(job['source'])].append(job)
        added = []
        for path in paths:
            try:
                signature = source_signature(path)
                source_hash = None
                damaged = ()
                if path in hashes:
                    if hashes[path] is None:
                        message = '无法读取文件，请检查权限或文件是否仍存在。'
                        continue
                    previous, source_hash, damaged = hashes[path]
                    if previous != signature:
                        message = '文件在检查期间发生变化，请重新导入。'
                        continue
                key = source_key(path)
                new_job, result_message = self.import_job(path, signature, songs[key], jobs[key],
                                                          source_hash, separation, stems_only=stems_only, damaged=damaged)
            except OSError:
                message='无法读取文件，请检查权限或文件是否仍存在。';continue
            if new_job is None:
                message=result_message;continue
            added.append(new_job);jobs[key].append(new_job)
        if added:
            self.data['jobs'].extend(added)
            self.save();self.localizedContentChanged.emit();self.start_next();self.changed.emit()
        if message:self.feedback(message)

    def import_job(self, path, signature, songs, jobs, source_hash, separation, *, stems_only=False, damaged=()):
        pending=[j for j in jobs if j['state'] in ('queued','running')]
        if any(pending_match(j, signature, separation, stems_only) for j in pending):
            return None, '这首歌已在分析队列中。'
        same_source = None
        if source_hash is not None:
            same_source = next((s for s in songs if s.get('source_sha256') == source_hash), None)
        if same_source is None:
            same_source = next((s for s in songs if not s.get('source_sha256') and s.get('source_signature') == signature), None)
        if same_source is None and len(songs)==1 and not songs[0].get('source_sha256'):
            previous = [j for j in jobs if j['state']=='complete' and not j.get('target_id')]
            if len(previous)==1 and previous[0].get('signature')==signature:same_source=songs[0]
        job = dict(id=uuid.uuid4().hex, source=str(path), signature=signature, separation=separation,
                   state='queued', progress=0, message='等待分离音轨' if stems_only else '等待分析')
        stale = []
        if stems_only:
            job['stems_only'] = True
            for previous in jobs:
                if previous['state'] != 'stems_ready' or previous['separation'] != separation:
                    continue
                stems = previous.get('stems', {})
                digest = stems.get('source_sha256')
                same_file = digest == source_hash if digest else previous.get('signature') == signature
                if not same_file:
                    continue
                if stems and complete_stems(stems, damaged):
                    return None, '音轨已就绪，请在任务列表导出。'
                stale.append(previous)
        if same_source is not None:
            try:
                if any(path in damaged for path, _ in audio_files(same_source)):
                    raise ValueError('Damaged cached track')
                load_song_result(same_source)
            except RESULT_ERRORS:
                if not stems_only:
                    target = same_source['song_id']
                    if any(j.get('target_id') == target for j in pending):
                        return None, '这首歌已在分析队列中。'
                    job.update(target_id=target, recording=recording_request(same_source),
                               separation=same_source.get('algorithm', {}).get('separation', 'htdemucs'), message='等待修复分析结果')
            else:
                if not stems_only or (same_source.get('algorithm',{}).get('separation')==separation
                                      and complete_stems(same_source)):
                    return None, '这首歌已有分析结果，请在歌曲库中打开。'
        for previous in stale:
            previous['state'] = 'retried'
        return job, None

    @Slot(str)
    def analyzeReadyJob(self, key):
        ready=self.ready_job(key)
        if not ready or ready['state']!='stems_ready':return
        stems=ready['stems'];source=source_key(stems['source'])
        existing=self.equivalent_song(stems)
        if existing:
            try:
                load_song_result(existing)
            except RESULT_ERRORS:
                pass
            else:
                self.feedback('这首歌已有分析结果，请在歌曲库中打开。');return
        if any(j['state'] in ('queued','running') and not j.get('stems_only') and source_key(j['source'])==source and
               ((stems.get('source_signature') and j.get('signature')==stems['source_signature']) or
                (j.get('recording') and j['recording']['decoded_sha256']==decoded_hash(stems))) for j in self.data['jobs']):
            self.feedback('这首歌已在分析队列中。');return
        job=dict(id=uuid.uuid4().hex, source=stems['source'], signature=stems.get('source_signature'),
                 recording=recording_request(stems), separation=ready['separation'], state='queued', progress=0, message='等待分析')
        if existing:
            job.update(target_id=existing['song_id'], separation=existing.get('algorithm',{}).get('separation','htdemucs'),
                       message='等待修复分析结果')
        self.data['jobs'].append(job)
        self.save();self.localizedContentChanged.emit();self.start_next();self.changed.emit()

    def install_analysis(self, song, target_id, result=None):
        index=next((i for i,s in enumerate(self.data['songs']) if s.get('song_id')==target_id),None)
        if index is None:return False
        old=self.data['songs'][index]
        if not same_recording(old, song):
            raise ValueError('Analysis belongs to a different recording')
        if result is None:
            result = load_song_result(song)
        current=self.song is old
        if current:self.remember_view()
        song=dict(song, name=old['name'], source=old.get('source') or song.get('source'),
                  source_signature=old.get('source_signature') or song.get('source_signature'))
        # Analysis output carries rebuild itself; user choices must be carried by hand.
        carried={k:old[k] for k in ('bpm_override','bar_offset') if old.get(k)}
        new=dict(song,song_id=target_id,view=dict(old.get('view',{})),analysis_versions=combined_versions(old, song),**carried)
        self.data['songs'][index]=new
        if current:
            loop_state=(self.loop,self.loop_a,self.loop_b,self.loop_initialized)
            playing=self.state_playing()
            loaded_path=self.player.source().toLocalFile()
            verified=recording_request(song)
            verified['original']=loaded_path
            keep_transport=bool(loaded_path and self.audio_song is old and prepared_original(verified))
            self.song=None
            self.select_song(index, result, keep_transport=keep_transport, resume=playing)
            self.loop,self.loop_a,self.loop_b,self.loop_initialized=loop_state
        return True
    @Slot(str, int)
    def moveQueued(self, key, step):
        if step not in (-1, 1):
            return
        jobs = self.data['jobs']
        # Only the queued slots define execution order. Other rows can include exports and failures.
        slots = [i for i, job in enumerate(jobs) if job['state'] == 'queued']
        for position, index in enumerate(slots):
            if jobs[index]['id'] != key:
                continue
            destination = position + step
            if 0 <= destination < len(slots):
                other = slots[destination]
                jobs[index], jobs[other] = jobs[other], jobs[index]
                self.save()
                self.localizedContentChanged.emit()
                self.changed.emit()
            return
    @Slot(int)
    def rebuildSong(self,index):
        if not 0<=index<len(self.data['songs']):return
        song=self.data['songs'][index];target=song.get('song_id')
        if any(j.get('target_id')==target and j['state'] in ['running','queued'] for j in self.data['jobs']):
            self.feedback('这首歌已在分析队列中。');return
        source=Path(song.get('source',''))
        if not source.is_file():source=Path(song['audio']['original'])
        if not source.is_file():self.feedback('原音频已不存在，请重新导入。');return
        # Content-addressed stages would otherwise reuse the old curves; a rebuild must miss.
        song['rebuild']=int(song.get('rebuild',0))+1
        separation=(self.active_separation if self.song is song else None) or song.get('algorithm',{}).get('separation') or self.default_separation
        self.data['jobs'].append(dict(id=uuid.uuid4().hex,source=str(source),target_id=target,
            recording=recording_request(song),separation=separation,state='queued',progress=0,message='等待重新分析',
            rebuild=song['rebuild']))
        self.save();self.localizedContentChanged.emit();self.start_next();self.changed.emit()

    @Slot(str)
    def cancelQueued(self, key):
        self.cancelQueuedJobs([key])

    @Slot('QVariantList')
    def cancelQueuedJobs(self, keys):
        selected = set(keys)
        # A selected job may already have started by the time the click reaches the controller.
        waiting = [j for j in self.data['jobs'] if j['state'] == 'queued' and j['id'] in selected]
        if not waiting:
            return
        for job in waiting:
            job.update(state='cancelled', message='已移出队列，可重试')
        self.save()
        self.localizedContentChanged.emit()
        self.changed.emit()
    @Slot(str)
    def removeJob(self,key):
        job=next((j for j in self.data['jobs'] if j['id']==key),None)
        if not job:return
        if job is self.active:
            job['remove_after_stop']=True;self.cancel();return
        self.data['jobs'].remove(job)
        if self.display_job is job:self.display_job=None
        self.save();self.localizedContentChanged.emit();self.changed.emit()
    @Slot()
    def removeDisplayedJob(self):
        job=self.presented_job()
        if job:self.removeJob(job['id'])
    def start_next(self):
        if self.save_pending:return
        if self.cache_task and self.cache_task.confirmed:return
        if self.closing or self.active or (self.process and (not self.reusable_worker or self.worker_closing)):return
        job=self.queued_job()
        if not job:
            if self.process and self.reusable_worker and not self.worker_closing:
                self.worker_closing=True;self.process.closeWriteChannel()
            return
        # The queued job is already saved. Both queued and running jobs recover as interrupted.
        self.active=job;self.display_job=job;job.update(state='running',message='准备分析');self.buffer=b''
        self.job_started = time.monotonic()
        self.job_timer.start()
        self.result_file=self.folder/(job['id']+'-result.json');self.log_file=self.folder/(job['id']+'.log')
        if self.process is None:
            p=QProcess(self);self.process=p;self.worker_closing=False
            env=QProcessEnvironment.systemEnvironment();env.insert('PYTHONIOENCODING','utf-8');env.insert('PYTHONUNBUFFERED','1');p.setProcessEnvironment(env)
            p.setWorkingDirectory(str(ROOT));p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            p.readyReadStandardOutput.connect(lambda proc=p:self.read_progress() if self.process is proc else None)
            p.finished.connect(lambda code,*args,proc=p:self.worker_exited(proc,code))
            p.errorOccurred.connect(lambda e,proc=p:self.worker_exited(proc,-1) if e==QProcess.ProcessError.FailedToStart else None)
            if self.reusable_worker:p.start(worker_python(),['-u',str(ROOT/'main.py'),'--analysis-worker'])
            else:
                args=['-u',str(self.worker),job['source'],'--standalone','--result-file',str(self.result_file),'--separation',job.get('separation','htdemucs')]
                if job.get('stems_only'):args.append('--stems-only')
                if job.get('recording'):args.extend(['--recording',json.dumps(job['recording'])])
                if job.get('rebuild'):args.extend(['--rebuild',str(job['rebuild'])])
                p.start(worker_python(),args)
        if self.reusable_worker:
            request=dict(id=job['id'],source=job['source'],result_file=str(self.result_file),separation=job.get('separation','htdemucs'))
            if job.get('recording'):request['recording']=job['recording']
            elif job.get('signature'):request['signature']=job['signature']
            if job.get('stems_only'):request['stems_only']=True
            if job.get('rebuild'):request['rebuild']=job['rebuild']
            self.process.write((json.dumps(request)+'\n').encode('utf-8'))
        self.localizedContentChanged.emit();self.changed.emit()

    def worker_exited(self,process,code):
        if self.process is not process:return
        self.read_progress()
        if self.active:self.finished(code)
        else:
            self.process=None;self.worker_closing=False;process.deleteLater();QTimer.singleShot(0,self.start_next)
            self.update_cache_access()

    def read_progress(self):
        if not self.process:return
        output=bytes(self.process.readAllStandardOutput())
        # The worker's completion event must survive a failed diagnostic write.
        try:
            with self.log_file.open('ab') as f:f.write(output)
        except OSError as error:
            print(f'Analysis log unavailable: {error}', file=sys.stderr)
        self.buffer+=output
        while b'\n' in self.buffer:
            line,self.buffer=self.buffer.split(b'\n',1)
            line=line.decode('utf-8',errors='replace')
            if line.startswith('VPL_JOB_DONE ') and self.reusable_worker and self.active:
                try:
                    done=json.loads(line[13:])
                    if done.get('id')==self.active['id']:
                        self.finished(int(done['code']),job_done=True,error_message=done.get('error'),
                                      reusable=done.get('reusable') is True)
                except (ValueError,TypeError,KeyError):pass
            elif line.startswith('VPL_EVENT ') and self.active:
                try:
                    event=json.loads(line[10:])
                    if 'notice' in event:
                        self.feedback(event['notice'],name=Path(self.active['source']).name)
                    elif self.active['state'] == 'running':
                        if 'segmentTotal' in event:
                            self.stage_progress = event
                            self.active['progress'] = event['progress']
                        else:
                            if 'message' in event:
                                self.stage_progress = None
                            self.active.update(event)
                        self.changed.emit()
                except (ValueError,TypeError):pass
            elif line.startswith(('VPL_VOCALS_READY ', 'VPL_STEMS_READY ', 'VPL_CURVE_READY ')) and self.active and self.active['state']=='running':
                kind, payload = line.split(' ', 1)
                try:
                    self.publish_preview(kind, json.loads(payload))
                except (ValueError, TypeError, KeyError):
                    pass
    def finished(self,code,*args,job_done=False,error_message=None,reusable=False):
        if not self.process or not self.active:return
        if not job_done:self.read_progress()
        if not self.active:return
        self.job_timer.stop()
        self.job_started = None
        self.stage_progress = None
        self.early_vocals = self.ready_curve = None
        p=self.process;job=self.active;self.active=None
        if not job_done:self.process=None
        if job['state']=='cancelled':job['message']='已取消，可重试'
        elif code==0 and self.result_file.exists():
            try:
                payload=json.loads(self.result_file.read_text(encoding='utf-8'))
                if job.get('stems_only'):
                    from vocalpitchlab.audio.stem_export import stem_sources
                    stems=payload['stems']
                    if not stem_sources(stems):raise ValueError('Missing exportable tracks')
                    job.update(state='stems_ready',message='音轨已就绪',progress=100,stems=stems)
                else:
                    self.finish_analysis(job,payload['song'])
            except RESULT_ERRORS:job.update(state='failed',message='结果未完整保存，请重试')
        elif error_message:
            job.update(state='failed',message=error_message)
        else:
            try:
                log = self.log_file.read_text(encoding='utf-8', errors='replace')[-12000:]
            except OSError:
                log = ''
            reason='音频读取或分析失败，可重新导入或重试'
            if 'RecordingChanged:' in log:reason='库内原录音无法恢复，请单独导入新录音。'
            elif 'out of memory' in log.lower():reason='显存或内存不足，关闭其他占用较大的程序后重试'
            elif 'PermissionError' in log:reason='文件访问受限，请检查文件权限后重试'
            elif 'No space left' in log or 'disk full' in log.lower():reason='磁盘空间不足，清理后重试'
            elif 'FileNotFoundError' in log:reason='音频或模型文件缺失，请检查后重试'
            job.update(state='failed',message=reason)
        if job is self.preview_job and job['state'] not in ('complete', 'stems_ready'):
            self.closePreview()
        if job.get('remove_after_stop'):
            self.data['jobs']=[j for j in self.data['jobs'] if j is not job]
            if self.display_job is job:self.display_job=None
        self.save();self.localizedContentChanged.emit();self.changed.emit()
        if job_done:
            if (code!=0 and not reusable) or not self.queued_job():
                self.worker_closing=True;p.closeWriteChannel()
        else:
            self.worker_closing=False;p.deleteLater()
        QTimer.singleShot(0,self.start_next)

    def finish_analysis(self, job, song):
        result=load_song_result(song)
        if job.get('target_id'):
            installed=self.install_analysis(song,job['target_id'],result)
        else:
            existing=self.equivalent_song(song)
            if existing:
                self.install_analysis(song,existing['song_id'],result)
            else:
                song['song_id'] = uuid.uuid4().hex
                self.data['songs'].append(song)
                if self.song is None:
                    self.select_song(len(self.data['songs'])-1, result)
                else:
                    self.feedback('《{name}》已分析完成', name=song['name'], completed_song_id=song['song_id'])
            installed=True
        if job is self.preview_job:
            if installed:
                self._preview.attach_preview(song, result)
            else:
                self.closePreview()
        job.pop('stems',None)
        job.update(state='complete',message='分析完成，已保存' if installed else '歌曲已移除，未恢复到歌曲库',progress=100)

    @Slot()
    def openCompletedSong(self):
        for index, song in enumerate(self.data['songs']):
            if song['song_id'] == self.completed_song_id:
                self.selectSong(index)
                return

    def stop_worker(self):
        if not self.process:return
        pid=int(self.process.processId())
        if sys.platform=='win32' and pid:
            try:subprocess.run(['taskkill','/PID',str(pid),'/T','/F'],creationflags=subprocess.CREATE_NO_WINDOW,capture_output=True,timeout=5)
            except (OSError,subprocess.TimeoutExpired):pass
        if self.process.state()!=QProcess.ProcessState.NotRunning:self.process.kill()
    @Slot()
    def cancel(self):
        if self.active:self.active.update(state='cancelled',message='正在取消');self.save();self.localizedContentChanged.emit();self.changed.emit();self.stop_worker()
    @Slot(str)
    def viewJob(self,key):
        if not self.active:self.display_job=next((j for j in self.data['jobs'] if j['id']==key),None);self.changed.emit()
    def can_retry(self, job):
        return job is not self.active and job['state'] in ('failed', 'cancelled', 'interrupted')

    @Slot()
    def retry(self):
        if self.display_job:
            self.retryJobs([self.display_job['id']])

    @Slot('QVariantList')
    def retryJobs(self, keys):
        selected = set(keys)
        jobs = self.data['jobs']
        pending = [j for j in jobs if j['state'] in ('queued', 'running')]
        targets = {j['target_id'] for j in pending if j.get('target_id')}
        sources = defaultdict(list)
        for job in pending:
            sources[source_key(job['source'])].append(job)
        added = []
        message = None
        for job in jobs:
            if job['id'] not in selected or not self.can_retry(job):
                continue
            target = job.get('target_id')
            if target and not any(s['song_id'] == target for s in self.data['songs']):
                message = '歌曲已从曲库移除，无法重试。'
                continue
            source = source_key(job['source'])
            signature = job.get('signature')
            if not job.get('recording'):
                path = Path(job['source'])
                try:
                    if not path.is_file():
                        message = '原音频已不存在，请重新导入。'
                        continue
                    signature = source_signature(path)
                except OSError:
                    message = '无法读取文件，请检查权限或文件是否仍存在。'
                    continue
            if target in targets or (not target and any(
                    pending_match(j, signature, job.get('separation'), job.get('stems_only'))
                    for j in sources[source])):
                message = '这首歌已在分析队列中。'
                continue
            replacement = {k: job[k] for k in ('source', 'target_id', 'recording', 'separation', 'stems_only') if k in job}
            if signature is not None:
                replacement['signature'] = signature
            replacement.update(id=uuid.uuid4().hex, state='queued', message='等待重试', progress=0)
            job['state'] = 'retried'
            if self.display_job is job:
                self.display_job = None
            added.append(replacement)
            sources[source].append(replacement)
            if target:
                targets.add(target)
        if added:
            jobs.extend(added)
            self.save()
            self.localizedContentChanged.emit()
            self.start_next()
            self.changed.emit()
        if message:
            self.feedback(message)
    @Slot()
    def shutdown(self):
        self.closing=True;self.presentation_queue.clear()
        self.save_retry.stop()
        if self.cache_task:
            self.cache_task.requestInterruption()
            self.cache_task.wait()
        self.closePreview()
        self.job_timer.stop()
        if self.tag_reader is not None:
            self.tag_reader.requestInterruption()
            self.tag_reader.wait()
        if self.import_hashes is not None:
            self.import_hashes.requestInterruption()
            self.import_hashes.wait()
        self.clear_transport()
        self.mix_load_queue=[];self.mix_loading=None;self._stop_mix()
        if self.stem_export:
            self.stem_export.requestInterruption()
            self.stem_export.wait()
        if self.presentation_process:
            self.presentation_process.blockSignals(True);self.presentation_process.kill();self.presentation_process.waitForFinished(3000);self.presentation_process=None
        for info in list(self.notes_processes.values()):
            process = info.get('process')
            if process is not None:
                process.blockSignals(True);process.kill();process.waitForFinished(1000)
        self.notes_processes.clear()
        self.remember_view();self.memory_timer.stop();self.changing=True;self.player.stop();self.changing=False
        self.vocal_player.stop()
        if self.piano:self.piano.close()
        if self.process:
            if self.active:self.active.update(state='interrupted',message='分析已中断，可重试')
            self.process.blockSignals(True);self.stop_worker();self.process.waitForFinished(3000);self.process=None
        for j in self.data['jobs']:
            if j['state']=='queued':j.update(state='interrupted',message='等待任务已中断，可重试')
        self.save()

class PitchView(QQuickPaintedItem):
    controllerChanged=Signal()
    def __init__(self,parent=None):
        super().__init__(parent);self._controller=None;self.setAntialiasing(True);self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton);self.setAcceptHoverEvents(True);self.hover_point=None;self.curve_cache=OrderedDict();self.cache_song=None;self.drag=None
        self.detail_key=None;self.detail_source=None;self.detail_chunks=OrderedDict();self.pen_cache={};self.controller_connections=[]
        self.piano_pressed = False
        self.layers=PlotLayers(self,note)
        self.layer_allocation_failed=False
        self.setOpaquePainting(True);self.setFillColor(QColor())
        self.observed_window=None;self.dpr_timer=QTimer(self);self.dpr_timer.setSingleShot(True);self.dpr_timer.timeout.connect(self.request_frame)
        self.widthChanged.connect(self.request_frame);self.heightChanged.connect(self.request_frame);self.windowChanged.connect(self.attach_window)
        self.attach_window(self.window())
    @Property(QObject,notify=controllerChanged)
    def controller(self):return self._controller
    @controller.setter
    def controller(self,value):
        self.end_piano_press()
        for connection in self.controller_connections:QObject.disconnect(connection)
        self.controller_connections=[]
        self._controller=value
        if value:self.controller_connections=[value.frameChanged.connect(self.request_frame),value.contentChanged.connect(self.request_frame)]
        self.controllerChanged.emit();self.request_frame()
    def request_frame(self,*args):
        if self.layer_allocation_failed:self.update();return
        try:
            if not self.layers.sync():self.update()
        except MemoryError:
            self.layer_allocation_failed=True;self.layers.hide(release=True);self.update()
    def attach_window(self,window):
        if self.observed_window is not None:
            self.end_piano_press()
            try:self.observed_window.removeEventFilter(self)
            except RuntimeError:pass
        self.observed_window=window
        if window is not None:window.installEventFilter(self)
        self.request_frame()
    def eventFilter(self,obj,event):
        if obj is self.observed_window:
            if event.type()==QEvent.Type.DevicePixelRatioChange:self.dpr_timer.start(0)
            elif event.type() in (QEvent.Type.FocusOut, QEvent.Type.WindowDeactivate, QEvent.Type.Hide):self.end_piano_press()
        return False
    def geometry_values(self):
        return 68,50,max(1,self.width()-80),max(1,self.height()-62)
    def _multi_mode(self):
        b=self._controller
        return bool(b and hasattr(b,'plot_tracks') and getattr(b,'track_states',None)
                    and isinstance(getattr(b,'song',None),dict) and b.song.get('tracks'))

    def curve_samples(self,key,span,pixels,series=None):
        b=self._controller
        times,values=series if series is not None else b.series[key]
        if self.cache_song is not b.song:
            self.curve_cache.clear();self.cache_song=b.song
        step=(times[-1]-times[0])/max(1,len(times)-1) if len(times)>1 else .01
        stride=lod_stride(span,pixels,step)
        overview=span>=40
        if overview:stride=max(stride,int(span/max(1,pixels)/step*3))
        cache_key=(id(times),id(values),stride,overview)
        if cache_key not in self.curve_cache:
            self.curve_cache[cache_key]=(times,values,(melody_outline if overview else stable_envelope)(times,values,stride))
            if len(self.curve_cache)>8:self.curve_cache.popitem(last=False)
        self.curve_cache.move_to_end(cache_key)
        return self.curve_cache[cache_key][2]
    def curve_pens(self,dark,overview):
        b=self._controller
        row=self.geometry_values()[3]/(b.high-b.low)
        # Bound pen variants during zoom while keeping wide ranges legible.
        scale=min(8,max(2,math.floor(row)))/8
        key=(dark,overview,scale)
        if key not in self.pen_cache:
            pens=[]
            for i in range(64):
                level=(i%16)/15;weight=.35+.65*(i//16)/3
                color=QColor('#8bc4ff' if dark else '#175b9f');color.setAlphaF((.68+.30*level)*weight)
                width=(1.2+3.2*level)*(.72 if overview else 1)*(.65+.35*weight)
                pen=QPen(color,max(.55,width*scale));pen.setCapStyle(Qt.PenCapStyle.RoundCap);pens.append(pen)
            self.pen_cache[key]=pens
        return self.pen_cache[key]
    def draw_curve(self,p,times,values,x,y,dark):
        b=self._controller
        levels=np.interp(times,*b.loudness)
        reliability=b.curve_reliability.get(b.primary)
        emphasis=np.interp(times,*reliability) if b.settings.get('cleanCurve',True) and reliability is not None else np.ones(len(times))
        buckets=[[] for _ in range(64)];previous=None;previous_level=.5;previous_emphasis=1.
        for t,v,level,weight in zip(times,values,levels,emphasis):
            if not np.isfinite(v):previous=None;continue
            point=QPointF(x(t),y(v))
            if previous is not None:
                bucket=min(15,int((level+previous_level)*.5*16))
                category=min(3,max(0,int(round(((weight+previous_emphasis)*.5-.35)/.65*3))))
                buckets[category*16+bucket].append(QLineF(previous,point))
            previous=point;previous_level=level;previous_emphasis=weight
        p.setBrush(Qt.BrushStyle.NoBrush)
        span=b.span or b.song['duration']
        for pen,lines in zip(self.curve_pens(dark,span>=40),buckets):
            if lines:p.setPen(pen);p.drawLines(lines)
    def draw_detail_curve(self,p,span,w,h,left,right,x,dark):
        """Reuse pixel-space segments in fixed chunks while the viewport scrolls.

        Keep the same samples, gaps, colors and line widths as draw_curve.
        Only the visible chunks are built; their LRU is bounded to 16384 segments.
        """
        b=self._controller;times,values=self.curve_samples(b.primary,span,w)
        if len(times)<2:return
        reliability=b.curve_reliability.get(b.primary) if b.settings.get('cleanCurve',True) else None
        key=(id(times),id(values),id(b.loudness[0]),id(b.loudness[1]),
             id(reliability[0]) if reliability is not None else None,id(reliability[1]) if reliability is not None else None,
             span,w,h,b.low,b.high,self.geometry_values()[1])
        if self.detail_key!=key:
            levels=np.interp(times,*b.loudness)
            emphasis=np.interp(times,*reliability) if reliability is not None else np.ones(len(times))
            intensity=np.minimum(15,((levels[:-1]+levels[1:])*.5*16).astype(int))
            category=np.clip(np.rint(((emphasis[:-1]+emphasis[1:])*.5-.35)/.65*3),0,3).astype(int)
            self.detail_styles=(category*16+intensity).astype(np.int8)
            self.detail_styles[~(np.isfinite(values[:-1])&np.isfinite(values[1:]))]=-1
            self.detail_chunks.clear();self.detail_key=key
            # Retain sources so replacing arrays cannot reuse a cached identity.
            self.detail_source=(times,values,b.loudness,reliability)
        a,c=np.searchsorted(times,[left,right]);start=max(0,a-1);end=min(len(times)-1,c)
        buckets=[[] for _ in range(64)]
        for chunk in range(start//256,(end+255)//256):
            if chunk not in self.detail_chunks:
                lo=chunk*256;hi=min(lo+256,len(times)-1)
                styles=self.detail_styles[lo:hi];groups={}
                px=times[lo:hi+1]*(w/span);py=self.geometry_values()[1]+(b.high-values[lo:hi+1])/(b.high-b.low)*h
                for style in np.unique(styles):
                    if style<0:continue
                    indices=np.flatnonzero(styles==style)
                    groups[int(style)]=(indices+lo,[QLineF(float(px[i]),float(py[i]),float(px[i+1]),float(py[i+1])) for i in indices])
                self.detail_chunks[chunk]=groups
                if len(self.detail_chunks)>64:self.detail_chunks.popitem(last=False)
            self.detail_chunks.move_to_end(chunk)
            for style,(indices,lines) in self.detail_chunks[chunk].items():
                if chunk*256<start or (chunk+1)*256>end:
                    first,last=np.searchsorted(indices,[start,end]);lines=lines[first:last]
                buckets[style].extend(lines)
        p.save();p.translate(x(0),0);p.setBrush(Qt.BrushStyle.NoBrush)
        for pen,lines in zip(self.curve_pens(dark,span>=40),buckets):
            if lines:p.setPen(pen);p.drawLines(lines)
        p.restore()
    def block_height(self,h):
        b=self._controller
        return max(1,min(20,h*.64/(b.high-b.low)))
    def draw_block(self,p,rect,dark,selected=False):
        fill=QLinearGradient(rect.topLeft(),rect.bottomLeft())
        fill.setColorAt(0,QColor(('#485d73' if selected else '#354455') if dark else ('#d2e4f5' if selected else '#e3ecf5')))
        fill.setColorAt(1,QColor(('#40556c' if selected else '#303e4e') if dark else ('#c9def2' if selected else '#dce7f1')))
        p.setBrush(fill);p.setPen(QPen(QColor(('#657e98' if selected else '#485b70') if dark else ('#9db9d4' if selected else '#bdcfdf')),.65))
        radius=min(4,rect.height()/2);p.drawRoundedRect(rect,radius,radius)
    def long_curve_layer(self,span,w,h,color):
        b=self._controller;dpr=self.window().devicePixelRatio() if self.window() else 1.
        reliability=b.curve_reliability.get(b.primary)
        dark=b.dark;key=(id(b.song),b.song['duration'],id(b.series[b.primary][0]),id(b.series[b.primary][1]),id(b.notes),id(b.loudness[0]),id(b.loudness[1]),id(reliability[0]) if reliability is not None else None,id(reliability[1]) if reliability is not None else None,span,w,h,b.low,b.high,dpr,b.show_blocks,b.show_curve,dark,b.settings.get('cleanCurve',True))
        if getattr(self,'layer_key',None)==key:return self.layer
        width=math.ceil(b.song['duration']/span*w)+2
        layer=QImage(math.ceil(width*dpr),math.ceil((h+2)*dpr),QImage.Format.Format_ARGB32_Premultiplied);layer.setDevicePixelRatio(dpr);layer.fill(0)
        painter=QPainter(layer);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if b.show_blocks:
            nh=self.block_height(h)
            for n in b.notes:
                self.draw_block(painter,QRectF(n['start']/span*w,(b.high-n['midi'])/(b.high-b.low)*h-nh/2,max(1.5,n['duration']/span*w),nh),dark)
        if b.show_curve:
            times,values=self.curve_samples(b.primary,span,w)
            self.draw_curve(painter,times,values,lambda t:t/span*w,lambda v:(b.high-v)/(b.high-b.low)*h,dark)
        painter.end();self.layer_key=key;self.layer=layer;self.layer_source=(b.song,b.series[b.primary],b.notes,b.loudness,reliability)
        return layer
    def interaction_context(self,left,right,x,y,x0,y0,w,h):
        b=self._controller
        if self._multi_mode():
            layers=b.plot_tracks()
            active_layer=next((layer for layer in layers if layer.get('active')),layers[-1] if layers else None)
            active_notes=active_layer['notes'] if active_layer else []
            visible=[n for n in active_notes if n['end']>=left and n['start']<=right]
            active=next((n for n in visible if n['start']<=b.t<n['end']),None)
            hovered=None;key_pitch=None;key_notes=[]
            if self.hover_point and b.settings['hoverNotes']:
                hx,hy=self.hover_point
                if 0<=hx<x0 and y0<=hy<=y0+h:
                    key_pitch=int(round(b.high-(hy-y0)/h*(b.high-b.low)))
                    if b.show_blocks:
                        for layer in layers:
                            key_notes.extend(n for n in layer['notes'] if n['midi']==key_pitch and n['end']>=left and n['start']<=right)
                elif b.show_blocks and x0<=hx<=x0+w and y0<=hy<=y0+h:
                    for layer in reversed(layers):
                        note=next((n for n in layer['notes'] if n['end']>=left and n['start']<=right and
                                   x(n['start'])-2<=hx<=x(n['end'])+2 and abs(hy-y(n['midi']))<=max(6,h*.4/(b.high-b.low))),None)
                        if note:
                            hovered=note;break
            highlighted=hovered or (active if b.settings['liveNotes'] else None)
            highlighted_pitch=key_pitch if key_pitch is not None else highlighted['midi'] if highlighted else None
            return dict(visible=visible,active=active,hovered=hovered,key_pitch=key_pitch,key_notes=key_notes,highlighted_pitch=highlighted_pitch)
        visible=[n for n in b.notes if n['end']>=left and n['start']<=right]
        active=next((n for n in visible if n['start']<=b.t<n['end']),None)
        hovered=None;key_pitch=None;key_notes=[]
        if self.hover_point and b.settings['hoverNotes']:
            hx,hy=self.hover_point
            if 0<=hx<x0 and y0<=hy<=y0+h:
                key_pitch=int(round(b.high-(hy-y0)/h*(b.high-b.low)))
                if b.show_blocks:key_notes=[n for n in visible if n['midi']==key_pitch]
            elif b.show_blocks and x0<=hx<=x0+w and y0<=hy<=y0+h:
                hovered=next((n for n in visible if x(n['start'])-2<=hx<=x(n['end'])+2 and abs(hy-y(n['midi']))<=max(6,h*.4/(b.high-b.low))),None)
        highlighted=hovered or (active if b.settings['liveNotes'] else None)
        highlighted_pitch=key_pitch if key_pitch is not None else highlighted['midi'] if highlighted else None
        return dict(visible=visible,active=active,hovered=hovered,key_pitch=key_pitch,key_notes=key_notes,highlighted_pitch=highlighted_pitch)
    def paint_multi(self,p):
        b=self._controller;dark=b.dark;grid='#2b2e34' if dark else '#edf0f3';bg='#202226' if dark else '#ffffff'
        x0,y0,w,h=self.geometry_values();left,right=b.x_range();span=min(b.span or b.song['duration'],b.song['duration'])
        x=lambda t:x0+(t-left)/span*w;y=lambda m:y0+(b.high-m)/(b.high-b.low)*h
        p.fillRect(self.boundingRect(),QColor(bg))
        context=self.interaction_context(left,right,x,y,x0,y0,w,h)
        p.setFont(QFont('Microsoft YaHei',9))
        p.save();p.setClipRect(QRectF(0,y0,self.width(),h))
        self.layers.paint_grid(p,x0,w,h,y,getattr(self.layers,'row_tint',None))
        pitches=[context['highlighted_pitch']]
        if b.preview_note is not None and time.monotonic()<b.preview_until:pitches.append(b.preview_note)
        self.layers.paint_keyboard(p,y0,h,pitches)
        beats=getattr(b,'beat_times',None);bpm=getattr(b,'bpm',None)
        ticks,bars=grid_ticks(left,right,span,beats,beat_period(beats,bpm),
                              getattr(b,'grid_phase',0),int(b.settings.get('beatsPerBar',4)),w)
        bar_grid='#454a54' if dark else '#d6dbe3'
        for tick,is_bar in zip(ticks,bars):
            p.setPen(QPen(QColor(bar_grid if is_bar else grid),.5))
            p.drawLine(QPointF(x(tick),y0),QPointF(x(tick),y0+h))
        p.restore();p.save();p.setClipRect(QRectF(x0,y0,w,h))
        if b.loop:p.fillRect(QRectF(x(b.loop_a),y0,x(b.loop_b)-x(b.loop_a),h),QColor('#124c97ff'))
        for layer in b.plot_tracks():
            color=QColor(layer['color']);opacity=float(layer.get('opacity',1.))
            if b.show_blocks:
                nh=self.block_height(h);fill=QColor(color);fill.setAlphaF(.30*opacity)
                stroke=QColor(color);stroke.setAlphaF(opacity);pen=QPen(stroke,.9 if layer.get('active') else .7)
                for note in layer['notes']:
                    if note['end']<left or note['start']>right:continue
                    rect=QRectF(x(note['start']),y(note['midi'])-nh/2,max(1.5,x(note['end'])-x(note['start'])),nh)
                    p.setBrush(fill);p.setPen(pen);p.drawRoundedRect(rect,min(3.,rect.height()/2),min(3.,rect.height()/2))
            if b.show_curve:
                times,values=self.curve_samples(layer['primary'],span,w,layer['series'])
                stroke=QColor(color);stroke.setAlphaF(opacity)
                pen=QPen(stroke,2.0 if layer.get('active') else 1.4)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap);pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen);p.setBrush(Qt.BrushStyle.NoBrush)
                path=QPainterPath();drawing=False
                a=max(0,int(np.searchsorted(times,left))-1);c=min(len(times),int(np.searchsorted(times,right))+1)
                for t,v in zip(times[a:c],values[a:c]):
                    if not np.isfinite(v):drawing=False;continue
                    point=QPointF(x(t),y(v))
                    if drawing:path.lineTo(point)
                    else:path.moveTo(point);drawing=True
                p.drawPath(path)
        if b.loop:
            for edge,label in [(b.loop_a,'A'),(b.loop_b,'B')]:
                p.setPen(QPen(QColor('#6badff' if dark else '#0071e3'),1.3));p.drawLine(QPointF(x(edge),y0),QPointF(x(edge),y0+h))
                p.setBrush(QColor('#6badff' if dark else '#0071e3'));p.drawRoundedRect(QRectF(x(edge)-8,y0,16,20),4,4)
                p.setPen(QColor('#101834' if dark else '#ffffff'));p.drawText(QRectF(x(edge)-8,y0,16,20),Qt.AlignmentFlag.AlignCenter,label)
        p.setPen(QPen(QColor('#60aaff' if dark else '#0071e3'),1.3));p.drawLine(QPointF(x(b.t),y0),QPointF(x(b.t),y0+h));p.restore()

    def paint(self,p):
        b=self._controller
        if not b or not b.song:return
        if self.layers.active:
            self.layers.paint_background(p);return
        if self._multi_mode():
            self.paint_multi(p);return
        state=b.playback;dark=b.dark;fg='#e0e7f4' if dark else '#344761';muted='#9eaec5' if dark else '#72809a';grid='#2b2e34' if dark else '#edf0f3';bg='#202226' if dark else '#ffffff'
        x0,y0,w,h=self.geometry_values();left,right=b.x_range();span=min(b.span or b.song['duration'],b.song['duration'])
        x=lambda t:x0+(t-left)/span*w;y=lambda m:y0+(b.high-m)/(b.high-b.low)*h
        p.fillRect(self.boundingRect(),QColor(bg))
        context=self.interaction_context(left,right,x,y,x0,y0,w,h)
        visible=context['visible'];active=context['active'];hovered=context['hovered'];key_pitch=context['key_pitch'];key_notes=context['key_notes'];highlighted_pitch=context['highlighted_pitch']
        p.setFont(QFont('Microsoft YaHei',9))
        p.save();p.setClipRect(QRectF(0,y0,self.width(),h))
        self.layers.paint_grid(p,x0,w,h,y,key_pitch if key_notes else None)
        pitches=[highlighted_pitch]
        if b.preview_note is not None and time.monotonic()<b.preview_until:pitches.append(b.preview_note)
        self.layers.paint_keyboard(p,y0,h,pitches)
        # Same tick source as the tiled path, so both render identical lines.
        beats=getattr(b,'beat_times',None);bpm=getattr(b,'bpm',None)
        ticks,bars=grid_ticks(left,right,span,beats,beat_period(beats,bpm),
                              getattr(b,'grid_phase',0),int(b.settings.get('beatsPerBar',4)),w)
        bar_grid='#454a54' if dark else '#d6dbe3'
        for tick,is_bar in zip(ticks,bars):
            p.setPen(QPen(QColor(bar_grid if is_bar else grid),.5))
            p.drawLine(QPointF(x(tick),y0),QPointF(x(tick),y0+h))
        p.restore();p.save();p.setClipRect(QRectF(x0,y0,w,h))
        if b.loop:p.fillRect(QRectF(x(b.loop_a),y0,x(b.loop_b)-x(b.loop_a),h),QColor('#124c97ff'))
        color=QColor(fg)
        dpr=self.window().devicePixelRatio() if self.window() else 1.
        layer_width=math.ceil(b.song['duration']/span*w)+2
        cached_layer=span>=40 and layer_width<16000 and math.ceil(layer_width*dpr)*math.ceil((h+2)*dpr)*4<=32*1024**2
        nh=self.block_height(h)
        if cached_layer:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
            p.drawImage(QPointF(x0-left/span*w,y0),self.long_curve_layer(span,w,h,color))
            if b.show_blocks:
                selected_path=QPainterPath()
                for n in visible:
                    if n is hovered or n is active or n['midi']==key_pitch:
                        rect=QRectF(x(n['start']),y(n['midi'])-nh/2,max(1.5,x(n['end'])-x(n['start'])),nh)
                        self.draw_block(p,rect,dark,True);selected_path.addRect(rect)
                if b.show_curve and not selected_path.isEmpty():
                    # Preserve the curve above selected blocks without invalidating the overview cache.
                    p.save();p.setClipPath(selected_path,Qt.ClipOperation.IntersectClip)
                    self.draw_detail_curve(p,span,w,h,left,right,x,dark);p.restore()
        else:
            if b.show_blocks:
                for n in visible:
                    rect=QRectF(x(n['start']),y(n['midi'])-nh/2,max(1.5,x(n['end'])-x(n['start'])),nh)
                    self.draw_block(p,rect,dark,n is hovered or n is active or n['midi']==key_pitch)
            if b.show_curve:
                self.draw_detail_curve(p,span,w,h,left,right,x,dark)
        guide=hovered or (min(key_notes,key=lambda n:n['start']) if key_notes else None)
        if guide:
            guide_color=QColor('#77b8ff' if dark else '#318ce8')
            if key_pitch is not None:guide_color.setAlpha(100)
            pen=QPen(guide_color,.8 if key_pitch is not None else 1);pen.setStyle(Qt.PenStyle.DashLine);p.setPen(pen)
            p.drawLine(QPointF(x0,y(guide['midi'])),QPointF(max(x0,x(guide['start'])),y(guide['midi'])))
        if b.loop:
            for edge,label in [(b.loop_a,'A'),(b.loop_b,'B')]:
                p.setPen(QPen(QColor('#6badff' if dark else '#0071e3'),1.3));p.drawLine(QPointF(x(edge),y0),QPointF(x(edge),y0+h))
                p.setBrush(QColor('#6badff' if dark else '#0071e3'));p.drawRoundedRect(QRectF(x(edge)-8,y0,16,20),4,4)
                p.setPen(QColor('#101834' if dark else '#ffffff'));p.drawText(QRectF(x(edge)-8,y0,16,20),Qt.AlignmentFlag.AlignCenter,label)
        p.setPen(QPen(QColor('#60aaff' if dark else '#0071e3'),1.3));p.drawLine(QPointF(x(b.t),y0),QPointF(x(b.t),y0+h));p.restore()
        labels=[]
        if b.settings['liveNotes']:labels.append((localized(b.settings.get('language'), '主音'),state['mainNote'],''))
        if b.settings['liveCurve']:
            parts=state['pitch'].split(' ',1);labels.append((localized(b.settings.get('language'), '曲线'),parts[0],parts[1] if len(parts)>1 else ''))
        if labels:
            box_w=116*len(labels);box_h=48
            bx=max(x0,min(x(b.t)-box_w/2,x0+w-box_w));by=max(2,y0-box_h-8)
            p.setPen(QPen(QColor('#4b5665' if dark else '#d4dee8'),.8));p.setBrush(QColor('#ed29333f' if dark else '#f4f4f8fc'));p.drawRoundedRect(QRectF(bx,by,box_w,box_h),14,14)
            for i,(caption,value,detail) in enumerate(labels):
                cx=bx+i*116+12
                font=QFont('Microsoft YaHei');font.setPixelSize(11);p.setFont(font);p.setPen(QColor(muted))
                p.drawText(QRectF(cx,by+5,94,14),Qt.AlignmentFlag.AlignVCenter,caption)
                font.setPixelSize(18);font.setBold(True);p.setFont(font);p.setPen(QColor('#b3d7ff' if dark else '#174c82'))
                p.drawText(QRectF(cx,by+20,52,24),Qt.AlignmentFlag.AlignVCenter,value)
                font.setPixelSize(11);font.setBold(False);p.setFont(font);p.setPen(QColor(muted))
                p.drawText(QRectF(cx+50,by+20,50,24),Qt.AlignmentFlag.AlignVCenter,detail)
                if i:
                    p.setPen(QPen(QColor('#46505c' if dark else '#dae2eb'),.7));p.drawLine(QPointF(cx-12,by+10),QPointF(cx-12,by+box_h-10))
    def mousePressEvent(self,event):
        b=self._controller
        if b and b.song:
            a,c=b.x_range();x0,y0,w,h=self.geometry_values();px,py=event.position().x(),event.position().y()
            if 0<=px<x0 and y0<=py<=y0+h:
                self.piano_pressed = True
                b.start_piano_preview(int(round(b.high-(py-y0)/h*(b.high-b.low))), hold=True)
                event.accept();return
            if not (x0<=px<=x0+w and y0<=py<=y0+h):event.ignore();return
            position=float(np.clip(a+(px-x0)/w*(c-a),0,b.song['duration']))
            mode='new'
            if b.loop:
                for edge,name in [(b.loop_a,'a'),(b.loop_b,'b')]:
                    if abs(x0+(edge-a)/(c-a)*w-px)<8:mode=name;break
            self.drag=dict(x=px,start=position,end=position,mode=mode,moved=False,resume=b.state_playing())
            b.drag_view=(a,c)
            if b.state_playing():b.player.pause()
            event.accept()
    def mouseDoubleClickEvent(self,event):
        self.mousePressEvent(event)
    def mouseMoveEvent(self,event):
        if self.piano_pressed:event.accept();return
        if not self.drag:return
        b=self._controller;a,c=b.x_range();x0,y0,w,h=self.geometry_values();px=event.position().x()
        self.drag['end']=float(np.clip(a+(px-x0)/w*(c-a),0,b.song['duration']))
        if abs(px-self.drag['x'])>=6:self.drag['moved']=True
        if self.drag['moved']:
            t=self.drag['end'];mode=self.drag['mode']
            if mode=='a':b.setLoopRange(min(t,b.loop_b-.25),b.loop_b)
            elif mode=='b':b.setLoopRange(b.loop_a,max(t,b.loop_a+.25))
            else:b.setLoopRange(min(t,self.drag['start']),max(t,self.drag['start']))
            b.loop=True;b.changed.emit()
        event.accept()
    def mouseReleaseEvent(self,event):
        if self.piano_pressed:
            self.end_piano_press();event.accept();return
        if not self.drag:return
        b=self._controller;drag=self.drag;self.drag=None;b.drag_view=None
        if drag['moved']:b.setLoop(True);b.seek(b.loop_a)
        else:b.seek(drag['start'])
        if drag['resume']:b.player.play()
        b.changed.emit();event.accept()
    def end_piano_press(self):
        if not self.piano_pressed:return
        self.piano_pressed = False
        self._controller.release_piano_preview()
    def mouseUngrabEvent(self):
        self.end_piano_press()
    def hoverMoveEvent(self,event):
        self.hover_point=(event.position().x(),event.position().y())
        self.setCursor(Qt.CursorShape.PointingHandCursor if event.position().x()<self.geometry_values()[0] else Qt.CursorShape.CrossCursor);self.request_frame()
    def hoverLeaveEvent(self,event):self.hover_point=None;self.request_frame()
    def wheelEvent(self,event):
        steps=(event.angleDelta().y() or event.angleDelta().x())/120
        if not steps:steps=(event.pixelDelta().y() or event.pixelDelta().x())/40
        if self._controller:self._controller.wheel(steps,event.modifiers().value)
        event.accept()

from PySide6.QtCore import QPointF,QLineF
def create_engine(controller):
    qmlRegisterType(PitchView,'VocalPitch',1,0,'PitchView')
    engine = LocalizedEngine()
    engine.rootContext().setContextProperty('backend',controller)
    engine.set_language(controller.settings['language'])
    controller.languageChanged.connect(engine.set_language)
    engine.load(QUrl.fromLocalFile(str(ROOT/'qml/Main.qml')));return engine
def main():
    if sys.platform=='win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('VocalPitchLab.Desktop')
    app=QGuiApplication(sys.argv);app.setOrganizationName('VocalPitchLab');app.setApplicationName('VocalPitchLab')
    app.setWindowIcon(QIcon(str(ROOT/'assets/vocalpitch.ico')))
    for name in ['msyh.ttc','msyhbd.ttc']:QFontDatabase.addApplicationFont(str((Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts')/name))
    app.setFont(QFont('Microsoft YaHei',10));folder=DATA_ROOT/'library';folder.mkdir(exist_ok=True)
    lock=QLockFile(str(folder/'app.lock'));lock.setStaleLockTime(0)
    if not lock.tryLock(0):return 0
    controller=Controller();app.installEventFilter(controller);engine=create_engine(controller)
    QTimer.singleShot(500,controller.preparePiano)
    if not engine.rootObjects():return 1
    app.aboutToQuit.connect(controller.shutdown);return app.exec()
if __name__=='__main__':sys.exit(main())
