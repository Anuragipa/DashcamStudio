import json
import os
import re
import subprocess
import struct
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QThread, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QDesktopServices, QFont, QFontDatabase
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QSlider, QFileDialog, QMessageBox, QDoubleSpinBox, QComboBox,
    QSplitter, QPlainTextEdit, QDialog)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from dashboard import Camera, Streets, SpeedGraph, recordings
from PySide6.QtWidgets import QCheckBox, QListWidget
from PySide6.QtCore import QTimer
from telemetry import scan_nmea, read_csv, lookup, write_csv
from vueroid import read_vueroid

def google_maps_url(point):
    return f'https://www.google.com/maps/search/?api=1&query={point.latitude:.7f}%2C{point.longitude:.7f}'

def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()

def run(args, timeout=60):
    return subprocess.run([ffmpeg(), '-hide_banner', '-nostdin'] + args,
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)

def export_video(source, destination, start, end, accurate=True):
    """Write a temporary file, then replace only after successful encode."""
    destination = Path(destination)
    if destination.resolve() == Path(source).resolve():
        raise ValueError('Choose a different filename from the original.')
    fd, temporary = tempfile.mkstemp(prefix='.dashcam-', suffix='.mp4', dir=destination.parent)
    os.close(fd)
    try:
        args = ['-y', '-ss', str(start), '-i', str(source), '-t', str(end-start),
                '-map', '0:v:0', '-map', '0:a:0?', '-sn', '-dn']
        if accurate:
            args += ['-c:v', 'libx264', '-preset', 'fast', '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac']
        else:
            args += ['-c', 'copy', '-avoid_negative_ts', 'make_zero']
        result = run(args + ['-movflags', '+faststart', temporary], timeout=86400)
        if result.returncode or os.path.getsize(temporary) == 0:
            raise RuntimeError(result.stderr[-6000:])
        os.replace(temporary, destination)
        return result.stderr[-3000:]
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

class Worker(QThread):
    done = Signal(object)
    failed = Signal(str)
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
    def run(self):
        try:
            self.done.emit(self.fn())
        except Exception as exc:
            self.failed.emit(str(exc))

class RouteMap(QWidget):
    """Offline geographic route view: no network requests or location uploads."""
    def __init__(self):
        super().__init__()
        self.points, self.current = [], None
        self.setMinimumSize(310, 240)
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor('#132133'))
        painter.setPen(QColor('#2a3e54'))
        for x in range(0, self.width(), 40):
            painter.drawLine(x, 0, x, self.height())
        for y in range(0, self.height(), 40):
            painter.drawLine(0, y, self.width(), y)
        painter.setPen(QColor('#b4c7dd'))
        painter.drawText(14, 24, 'OFFLINE ROUTE MAP  •  NORTH ↑')
        if not self.points:
            painter.drawText(self.rect(), Qt.AlignCenter, 'No usable GPS track\nImport a timed CSV or inspect metadata')
            return
        import math
        # Local equirectangular projection with antimeridian unwrapping.
        origin = self.points[0].longitude
        latitude = sum(p.latitude for p in self.points) / len(self.points)
        def project(p):
            lon = (p.longitude-origin+180) % 360 - 180
            return lon * max(0.01, math.cos(math.radians(latitude))), -p.latitude
        xy = [project(p) for p in self.points]
        xmin, xmax = min(x for x,y in xy), max(x for x,y in xy)
        ymin, ymax = min(y for x,y in xy), max(y for x,y in xy)
        scale = min((self.width()-60)/max(xmax-xmin, .0001), (self.height()-85)/max(ymax-ymin, .0001))
        def pixel(p):
            x,y = project(p)
            return int(self.width()/2+(x-(xmin+xmax)/2)*scale), int(self.height()/2+12+(y-(ymin+ymax)/2)*scale)
        painter.setPen(QPen(QColor('#50bfff'), 2))
        for a,b in zip(self.points, self.points[1:]):
            if b.seconds-a.seconds <= 2:
                painter.drawLine(*pixel(a), *pixel(b))
        if self.current:
            painter.setBrush(QColor('#ffbf5a'))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(*[v-6 for v in pixel(self.current)], 12, 12)
        painter.setPen(QColor('#b4c7dd'))
        painter.drawText(14, self.height()-14, 'Geographic route • street map opens on request')

class Viewer(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('Dashcam Studio 1.3 • VUEROID S1 4K')
        self.resize(1250, 800)
        self.path, self.points, self.workers, self.report = None, [], [], ''
        self.telemetry_source = 'No telemetry loaded'
        self.exporting = False
        self.loading = False
        self.load_generation = 0
        self.initial_speed = None
        root = QWidget(); self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        top = QHBoxLayout(); layout.addLayout(top)
        self.open_button = self.button(top, 'Open footage', self.open_video)
        self.csv_button = self.button(top, 'Import GPS CSV', self.import_csv)
        self.button(top, 'Inspect metadata', self.show_report)
        self.button(top, 'Export GPS CSV', self.save_csv)
        self.name = QLabel('Open an MP4 to begin'); top.addWidget(self.name, 1)
        split = QSplitter(); layout.addWidget(split, 1)
        self.queue = []
        self.index = -1
        self.library = QListWidget()
        self.library.hide()
        self.library.itemActivated.connect(lambda item: self.select_clip(self.library.row(item)))
        split.addWidget(self.library)
        cameras = QSplitter(Qt.Vertical)
        split.addWidget(cameras)
        self.video = Camera()
        self.back = Camera()
        cameras.addWidget(self.video)
        cameras.addWidget(self.back)
        self.back.hide()
        self.rear = QMediaPlayer(self)
        self.rear.setVideoOutput(self.back.item)
        self.rear.errorOccurred.connect(lambda *_: self.statusBar().showMessage('Rear camera: ' + self.rear.errorString()))
        self.scan_button = self.button(top, 'Scan SD / folder', self.scan)
        self.continuous = QCheckBox('Auto-next')
        self.continuous.setChecked(True)
        top.addWidget(self.continuous)
        tools = QHBoxLayout()
        layout.addLayout(tools)
        self.button(tools, 'Previous', lambda: self.select_clip(self.index - 1))
        self.button(tools, 'Next', lambda: self.select_clip(self.index + 1))
        tools.addWidget(QLabel('Scroll to zoom  •  Drag to pan  •  Double-click to reset'), 1)
        self.button(tools, 'Snapshot', self.video.snapshot)
        self.rear_shot = self.button(tools, 'Rear snapshot', self.back.snapshot)
        self.rear_shot.hide()
        side = QWidget(); right = QVBoxLayout(side); split.addWidget(side)
        self.speed = QLabel('— km/h'); self.speed.setStyleSheet('font-size: 38px; color: #ffbf5a;')
        right.addWidget(self.speed)
        self.location = QLabel('GPS unavailable'); right.addWidget(self.location)
        self.map = RouteMap(); right.addWidget(self.map, 1)
        self.streets = Streets(self.map)
        right.addWidget(self.streets, 1)
        self.streets.hide()
        credit = QLabel('<a style="color:#7ddaff" href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>')
        credit.setOpenExternalLinks(True)
        credit.hide()
        right.addWidget(credit)
        self.online = QCheckBox('Street map • sends map area to OSM')
        right.addWidget(self.online)
        self.online.toggled.connect(self.streets.setVisible)
        self.online.toggled.connect(credit.setVisible)
        self.online.toggled.connect(self.map.setHidden)
        self.button(right, 'Open current location in Google Maps', self.street_map)
        self.status = QLabel('Telemetry status: no video opened'); self.status.setWordWrap(True); right.addWidget(self.status)
        right.addWidget(QLabel('GPS alignment: video time of first sample (seconds)'))
        self.offset = QDoubleSpinBox(); self.offset.setRange(-86400,86400); self.offset.setDecimals(3)
        self.offset.valueChanged.connect(self.update_position); right.addWidget(self.offset)
        right.addWidget(QLabel('NMEA alignment starts at 0 by assumption.\nAdjust against the visible stamp if available.'))
        split.setSizes([210, 680, 360])
        self.player = QMediaPlayer(); self.audio = QAudioOutput(); self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video.item)
        self.graph = SpeedGraph(self)
        layout.addWidget(self.graph)
        self.player.playbackStateChanged.connect(self.sync)
        self.player.playbackRateChanged.connect(self.rear.setPlaybackRate)
        self.player.mediaStatusChanged.connect(self.advance)
        self.sync_timer = QTimer(self)
        self.sync_timer.timeout.connect(self.sync)
        self.sync_timer.start(300)
        self.player.positionChanged.connect(self.update_position)
        self.player.durationChanged.connect(self.duration_changed)
        self.player.errorOccurred.connect(lambda *_: self.statusBar().showMessage('Playback error: '+self.player.errorString()))
        self.timeline = QSlider(Qt.Horizontal); layout.addWidget(self.timeline)
        self.timeline.sliderMoved.connect(self.player.setPosition)
        controls = QHBoxLayout(); layout.addLayout(controls)
        self.button(controls, '−5 s', lambda: self.player.setPosition(max(0,self.player.position()-5000)))
        self.play_button = self.button(controls, 'Play / Pause', self.toggle)
        self.button(controls, '+5 s', lambda: self.player.setPosition(self.player.position()+5000))
        self.time = QLabel('00:00 / 00:00'); controls.addWidget(self.time)
        controls.addWidget(QLabel('Playback rate'))
        rates = QComboBox(); rates.addItems(['0.25','0.5','1','1.5','2']); rates.setCurrentText('1')
        rates.currentTextChanged.connect(lambda v:self.player.setPlaybackRate(float(v))); controls.addWidget(rates)
        controls.addWidget(QLabel('Volume')); volume = QSlider(Qt.Horizontal); volume.setRange(0,100); volume.setValue(70)
        self.audio.setVolume(.7); volume.valueChanged.connect(lambda v:self.audio.setVolume(v/100)); controls.addWidget(volume)
        trim = QHBoxLayout(); layout.addLayout(trim)
        self.start, self.end = QDoubleSpinBox(), QDoubleSpinBox()
        for field in (self.start,self.end): field.setRange(0,864000); field.setDecimals(3); field.setSuffix(' s')
        self.button(trim, 'Mark In', lambda:self.start.setValue(self.player.position()/1000)); trim.addWidget(self.start)
        self.button(trim, 'Mark Out', lambda:self.end.setValue(self.player.position()/1000)); trim.addWidget(self.end)
        self.mode = QComboBox(); self.mode.addItems(['Accurate trim • re-encode H.264','Fast trim • keyframe boundaries'])
        trim.addWidget(self.mode,1)
        self.export_button = self.button(trim, 'Export MP4', self.export)
        self.statusBar().showMessage('Portable viewer • original footage is never edited')
        self.setAcceptDrops(True)

    def button(self, layout, title, fn):
        button = QPushButton(title); button.clicked.connect(fn); layout.addWidget(button); return button
    def job(self, fn, done):
        worker = Worker(fn); self.workers.append(worker)
        worker.done.connect(done); worker.failed.connect(lambda message:QMessageBox.warning(self,'Operation failed',message))
        worker.finished.connect(lambda:self.workers.remove(worker)); worker.start(); return worker
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls(): event.acceptProposedAction()
    def dropEvent(self, event):
        if event.mimeData().urls() and not self.exporting:
            self.load(event.mimeData().urls()[0].toLocalFile())
    def open_video(self):
        path,_ = QFileDialog.getOpenFileName(self,'Open footage','','Video (*.mp4 *.mov *.mkv *.avi);;All files (*)')
        if path: self.load(path)
    def scan(self):
        folder = QFileDialog.getExistingDirectory(self, 'Choose SD card or recording folder')
        if not folder:
            return
        token = self.load_generation
        self.scan_button.setEnabled(False)
        self.statusBar().showMessage('Scanning for MP4 recordings…')

        def ready(entries):
            if token != self.load_generation or self.exporting:
                return
            if not entries:
                self.statusBar().showMessage('No MP4 recordings found')
                return
            self.queue = entries
            self.library.clear()
            for primary, rear in entries:
                self.library.addItem(('F + R   ' if rear else '') + primary.name)
                self.library.item(self.library.count()-1).setToolTip(str(primary))
            self.library.show()
            self.select_clip(0)
        worker = self.job(lambda: recordings(folder), ready)
        worker.finished.connect(lambda: self.scan_button.setEnabled(True))

    def select_clip(self, index):
        if self.exporting or not 0 <= index < len(self.queue):
            return
        path, rear = self.queue[index]
        if not path.is_file():
            self.statusBar().showMessage('Recording unavailable. Check the SD card.')
            return
        self.index = index
        self.library.setCurrentRow(index)
        self.load(path, rear, True)

    def advance(self, status):
        if status == QMediaPlayer.EndOfMedia and self.continuous.isChecked() and self.index >= 0:
            generation = self.load_generation
            def next_clip():
                if generation == self.load_generation and self.player.mediaStatus() == QMediaPlayer.EndOfMedia:
                    self.select_clip(self.index + 1)
            QTimer.singleShot(0, next_clip)

    def sync(self, *_):
        if self.back.isHidden() or self.loading or self.rear.mediaStatus() in (
                QMediaPlayer.NoMedia, QMediaPlayer.LoadingMedia, QMediaPlayer.InvalidMedia):
            return
        position = self.player.position()
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        if self.rear.duration() and position >= self.rear.duration():
            self.rear.pause()
            return
        if abs(self.rear.position() - position) > (180 if playing else 0):
            self.rear.setPosition(position)
        if playing and self.rear.playbackState() != QMediaPlayer.PlayingState:
            self.rear.play()
        elif not playing and self.rear.playbackState() == QMediaPlayer.PlayingState:
            self.rear.pause()

    def load(self, path, rear=None, queued=False):
        if self.exporting or not Path(path).is_file():
            return
        if not queued:
            self.index = -1
            self.queue = []
            self.library.hide()
            self.library.clear()
            self.online.setChecked(False)
        self.rear.stop()
        self.rear.setSource(QUrl.fromLocalFile(str(rear)) if rear else QUrl())
        self.back.setVisible(bool(rear))
        self.rear_shot.setVisible(bool(rear))
        for camera in (self.video, self.back):
            camera.zoom = 1
            camera.fit()
        if not Path(path).is_file(): return
        self.load_generation += 1
        generation = self.load_generation
        self.loading = True; self.initial_speed = None
        self.play_button.setEnabled(False)
        self.player.stop(); self.path = str(Path(path).resolve()); self.name.setText(Path(path).name)
        self.points=[]; self.map.points=[]; self.map.current=None; self.map.update(); self.offset.setValue(0)
        self.start.setValue(0); self.end.setValue(0); self.report='Scanning metadata…'
        self.telemetry_source='Loading GPS and speed before playback…'; self.status.setText(self.telemetry_source)
        self.speed.setText('Loading…'); self.location.setText('Reading GPS track…')
        self.statusBar().showMessage('Loading GPS and speed… playback starts when ready')
        self.player.setSource(QUrl.fromLocalFile(self.path)); self.player.setPosition(0)
        captured = self.path
        def inspect():
            note = ''
            try:
                points = read_vueroid(captured)
            except (ValueError, OSError, struct.error) as exc:
                points = []; note = 'S1 metadata: '+str(exc)+'\n'
            if points:
                return points, note, 'VUEROID S1 TXET: '+str(len(points))+' GPS/speed samples synchronized by MP4 timestamps. Sample-verified layout.'
            points = scan_nmea(captured)
            status = ('NMEA RMC: '+str(len(points))+' points; first sample assumed at video 0. Verify alignment.'
                if points else 'No supported telemetry found. Proprietary GPS or burned-in stamps may still exist. Import CSV to synchronize.')
            return points, note, status
        def complete(result):
            if generation != self.load_generation: return
            points,note,status = result
            # Do not overwrite CSV that the user imported while scanning.
            if not self.telemetry_source.startswith('CSV:'):
                self.points=points; self.map.points=points
                self.telemetry_source = status
            self.loading = False; self.play_button.setEnabled(True)
            self.player.setPosition(0)
            self.update_position()
            self.initial_speed = self.speed.text()
            self.statusBar().showMessage('GPS ready • playback started' if self.points else 'Playback started • no supported GPS data')
            self.player.play()
            # Codec diagnostics must never delay telemetry display or playback.
            self.report = note+'Reading video codec details…'
            def probed(report):
                if generation == self.load_generation: self.report = note+report
            self.job(lambda:run(['-i',captured], timeout=60).stderr,probed)
        worker = self.job(inspect,complete)
        def failed(message):
            if generation != self.load_generation:return
            self.loading=False;self.play_button.setEnabled(True)
            self.telemetry_source='Telemetry inspection failed; video playback remains available.'
            self.report=message;self.update_position();self.player.play()
        worker.failed.connect(failed)
    def duration_changed(self, duration):
        self.timeline.setRange(0,duration); self.end.setValue(duration/1000)
    def toggle(self):
        if self.loading:return
        if self.player.playbackState()==QMediaPlayer.PlayingState: self.player.pause()
        else: self.player.play()
    def update_position(self, *_):
        self.graph.update()
        self.streets.update()
        position=self.player.position()
        if not self.timeline.isSliderDown(): self.timeline.setValue(position)
        def clock(ms):
            s=int(ms/1000); return f'{s//3600:02}:{s//60%60:02}:{s%60:02}'
        self.time.setText(clock(position)+' / '+clock(self.player.duration()))
        point=lookup(self.points,position/1000,self.offset.value())
        self.map.current=point; self.map.update()
        self.speed.setText('Loading…' if self.loading else f'{point.speed_kmh:.1f} km/h' if point and point.speed_kmh is not None else '— km/h')
        self.location.setText('Reading GPS track…' if self.loading else f'{point.latitude:.6f}, {point.longitude:.6f}' if point else 'GPS unavailable at this time')
        self.status.setText(self.telemetry_source)
    def import_csv(self):
        if not self.path: return QMessageBox.information(self,'Open footage','Open a video first.')
        path,_=QFileDialog.getOpenFileName(self,'Import timed GPS CSV','','CSV (*.csv)')
        if not path: return
        try:
            points=read_csv(path)
        except Exception as exc: return QMessageBox.warning(self,'CSV error',str(exc))
        self.points=points; self.map.points=points; self.offset.setValue(0)
        self.telemetry_source='CSV: '+Path(path).name+f' • {len(points)} points'; self.update_position()
    def street_map(self):
        p=self.map.current
        if not p: return QMessageBox.information(self,'GPS unavailable','No usable coordinate at the current playback time.')
        self.player.pause()
        if not QDesktopServices.openUrl(QUrl(google_maps_url(p))):
            QMessageBox.warning(self,'Browser unavailable','Windows could not open your browser for Google Maps.')
    def show_report(self):
        dialog=QDialog(self); dialog.setWindowTitle('Video and telemetry inspection'); dialog.resize(820,570)
        layout=QVBoxLayout(dialog); text=QPlainTextEdit(); text.setReadOnly(True)
        text.setPlainText(f'File: {self.path}\n\n{self.telemetry_source}\n\n{self.report}\n\nS1 TXET decoding supports the layout verified on the supplied V1.6.0 sample. Other layouts fall back to NMEA/CSV. NMEA discovery does not prove video alignment. No OCR or invented GPS values.'); layout.addWidget(text)
        def save():
            path,_=QFileDialog.getSaveFileName(dialog,'Save report','metadata-report.txt','Text (*.txt)')
            if path:
                try: Path(path).write_text(text.toPlainText(),encoding='utf-8')
                except OSError as exc: QMessageBox.warning(dialog,'Save failed',str(exc))
        self.button(layout,'Save report',save); dialog.exec()
    def save_csv(self):
        if not self.points: return QMessageBox.information(self,'No telemetry','There are no supported telemetry points to export.')
        path,_=QFileDialog.getSaveFileName(self,'Export GPS CSV','track.csv','CSV (*.csv)')
        if path:
            try: write_csv(path,self.points,offset=self.offset.value())
            except OSError as exc: QMessageBox.warning(self,'Save failed',str(exc))
    def export(self):
        if not self.path or self.exporting: return
        start,end=self.start.value(),self.end.value()
        if not 0 <= start < end <= self.player.duration()/1000+.001:
            return QMessageBox.warning(self,'Invalid trim','Set In before Out, within the video duration.')
        accurate=self.mode.currentIndex()==0
        if not accurate:
            QMessageBox.information(self,'Fast trim','Fast export uses codec keyframes. Its start and duration may differ from your marks. Use accurate trim for precise cuts. Embedded proprietary telemetry is omitted.')
        destination,_=QFileDialog.getSaveFileName(self,'Export MP4',str(Path(self.path).with_name(Path(self.path).stem+'_trim.mp4')),'MP4 (*.mp4)')
        if not destination: return
        if not destination.lower().endswith('.mp4'): destination+='.mp4'
        if Path(destination).resolve()==Path(self.path).resolve():
            return QMessageBox.warning(self,'Original protected','Choose a different filename from the original.')
        self.player.pause(); self.exporting=True; self.export_button.setEnabled(False); self.open_button.setEnabled(False)
        self.statusBar().showMessage('Exporting… large 4K files may take several minutes. Keep this window open.')
        source=self.path; points=list(self.points); offset=self.offset.value()
        def task():
            export_video(source,destination,start,end,accurate)
            # Sidecar is useful only for accurate exports; copy mode has uncertain time origin.
            if points and accurate:
                csv_path=Path(destination).with_suffix('.csv')
                # Never silently overwrite another existing sidecar.
                if csv_path.exists():
                    return 'Video saved. Existing CSV was preserved; export telemetry separately.'
                try: write_csv(csv_path,points,start,end,offset)
                except Exception as exc: return 'Video saved; CSV failed: '+str(exc)
            return 'Video saved.'+(' A synchronized GPS CSV was saved alongside it.' if points and accurate else '')
        worker=self.job(task,lambda message:QMessageBox.information(self,'Export complete',message+'\n'+destination))
        def finish():
            self.exporting=False; self.export_button.setEnabled(True); self.open_button.setEnabled(True)
            self.statusBar().showMessage('Export finished')
        worker.finished.connect(finish)
    def closeEvent(self,event):
        if self.workers:
            QMessageBox.information(self,'Operation running','Wait for metadata inspection or export to finish before closing.'); event.ignore()
        else: self.rear.stop(); self.player.stop(); event.accept()

def configure(app):
    font_path = Path('C:/Windows/Fonts/segoeui.ttf')
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))
    app.setFont(QFont('Segoe UI',10))
    app.setStyle('Fusion')
    app.setStyleSheet('QWidget { background:#101a28; color:#e8eff7; font-size:13px; } QPushButton { background:#253b55; padding:9px; border-radius:5px; } QPushButton:hover { background:#365575; } QPushButton:disabled { color:#697888; } QSlider::groove:horizontal { height:6px; background:#344860; } QSlider::handle:horizontal { background:#50bfff; width:14px; margin:-5px 0; border-radius:5px; } QDoubleSpinBox,QComboBox,QPlainTextEdit { background:#1b2a3e; padding:5px; }')

def self_test(video, report):
    """Exercise the packaged runtime without opening a visible window."""
    os.environ['QT_QPA_PLATFORM']='offscreen'
    from PySide6.QtCore import QEventLoop,QTimer
    app=QApplication([]); configure(app)
    window=Viewer(); window.load(video)
    loop=QEventLoop(); QTimer.singleShot(5000,loop.quit); loop.exec()
    result={'ffmpeg_exists':Path(ffmpeg()).is_file(), 'duration_ms':window.player.duration(),
            'playback_error':window.player.errorString(), 'metadata':window.report,
            'gps_points':len(window.points), 'initial_speed':window.initial_speed}
    if result['duration_ms']>0 and not result['playback_error']:
        destination=str(Path(report).with_suffix('.mp4'))
        export_video(video,destination,0,min(1,result['duration_ms']/1000),True)
        result['export_decode_ok']=run(['-i',destination,'-f','null','-']).returncode==0
    Path(report).write_text(json.dumps(result,indent=2),encoding='utf-8')
    while window.workers:
        app.processEvents()
        QThread.msleep(10)
    return 0 if result.get('export_decode_ok') else 1

def main():
    if len(sys.argv)==4 and sys.argv[1]=='--self-test':
        sys.exit(self_test(sys.argv[2],sys.argv[3]))
    app=QApplication(sys.argv); app.setStyle('Fusion')
    configure(app)
    window=Viewer(); window.show()
    if len(sys.argv)>1: window.load(sys.argv[1])
    sys.exit(app.exec())

if __name__=='__main__': main()
