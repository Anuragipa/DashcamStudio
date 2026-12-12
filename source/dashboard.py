"""Playback and telemetry widgets for VUEROID recordings."""
import math
import re
from pathlib import Path
from PySide6.QtCore import Qt, QPointF, QUrl, QStandardPaths
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget, QGraphicsScene, QGraphicsView, QFileDialog, QMessageBox
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkDiskCache


def recordings(folder):
    files = sorted((p for p in Path(folder).rglob('*')
                    if p.suffix.lower() == '.mp4' and p.is_file()),
                   key=lambda p: (p.name.casefold(), str(p)))
    groups = {}
    for p in files:
        match = re.fullmatch(r'(\d{8}_\d{6}_.*?)_([FR])_(.+)', p.name.upper())
        if match:
            prefix, camera, suffix = match.groups()
            groups.setdefault((prefix, suffix), {}).setdefault(camera, []).append(p)
    pairs = {}
    for group in groups.values():
        if len(group.get('F', [])) == len(group.get('R', [])) == 1:
            pairs[group['F'][0]] = group['R'][0]
    rear = set(pairs.values())
    return [(p, pairs.get(p)) for p in files if p not in rear]


class Camera(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.item = QGraphicsVideoItem()
        self.scene().addItem(self.item)
        self.item.nativeSizeChanged.connect(self.fit)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setMinimumSize(160, 100)
        self.zoom = 1

    def fit(self, *_):
        size = self.item.nativeSize()
        if size.isEmpty():
            return
        self.item.setSize(size)
        self.setSceneRect(self.item.boundingRect())
        self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)
        self.scale(self.zoom, self.zoom)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def wheelEvent(self, event):
        old = self.zoom
        self.zoom = min(8, max(1, old * 1.25 ** (event.angleDelta().y() / 120)))
        self.scale(self.zoom / old, self.zoom / old)

    def mouseDoubleClickEvent(self, event):
        self.zoom = 1
        self.fit()

    def snapshot(self):
        image = self.item.videoSink().videoFrame().toImage()
        if image.isNull():
            QMessageBox.information(self, 'Snapshot', 'Wait for a decoded frame.')
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Save full frame', 'frame.png', 'PNG (*.png)')
        if path and not image.save(path, 'PNG'):
            QMessageBox.warning(self, 'Snapshot', 'Could not save this image.')


class SpeedGraph(QWidget):
    def __init__(self, viewer):
        super().__init__()
        self.viewer = viewer
        self.setFixedHeight(78)
        self.setToolTip('Speed in km/h • click to seek')

    def mousePressEvent(self, event):
        player = self.viewer.player
        player.setPosition(round(event.position().x() / self.width() * player.duration()))

    def paintEvent(self, event):
        v = self.viewer
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#17283c'))
        duration = max(1, v.player.duration())
        peak = max((p.speed_kmh or 0 for p in v.points), default=0)
        painter.setPen(QColor('#b9ccdf'))
        painter.drawText(8, 15, f'SPEED   •   Peak {peak:.1f} km/h' if any(
            p.speed_kmh is not None for p in v.points) else 'SPEED   •   No speed data')
        painter.setPen(QPen(QColor('#47d7ba'), 2))
        previous = None
        for p in v.points:
            if p.speed_kmh is None:
                previous = None
                continue
            xy = QPointF((p.seconds + v.offset.value()) * 1000 * self.width() / duration,
                         74 - 51 * p.speed_kmh / max(1, peak))
            if previous and p.seconds - previous[0] <= 2:
                painter.drawLine(previous[1], xy)
            previous = (p.seconds, xy)
        x = int(v.player.position() * self.width() / duration)
        painter.setPen(QColor('#ffbf5a'))
        painter.drawLine(x, 0, x, 78)


class Streets(QWidget):
    def __init__(self, route):
        super().__init__()
        self.route = route
        self.zoom = 15
        self.tiles = {}
        self.pending = set()
        self.network = QNetworkAccessManager(self)
        cache = QNetworkDiskCache(self.network)
        cache.setCacheDirectory(QStandardPaths.writableLocation(QStandardPaths.CacheLocation) + '/tiles')
        self.network.setCache(cache)
        self.setMinimumHeight(140)
        self.setToolTip('Scroll to zoom • follows playback')

    def wheelEvent(self, event):
        self.zoom = min(18, max(3, self.zoom + (1 if event.angleDelta().y() > 0 else -1)))
        self.update()

    def request(self, key):
        self.pending.add(key)
        request = QNetworkRequest(QUrl('https://tile.openstreetmap.org/' + key))
        request.setRawHeader(b'User-Agent', b'DashcamStudio/1.3 (+https://github.com/Anuragipa/DashcamStudio)')
        reply = self.network.get(request)

        def finish():
            image = QPixmap()
            image.loadFromData(reply.readAll())
            self.pending.remove(key)
            if len(self.tiles) >= 128:
                self.tiles.pop(next(iter(self.tiles)))
            self.tiles[key] = image
            reply.deleteLater()
            self.update()
        reply.finished.connect(finish)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#203445'))
        point = self.route.current
        if point is None:
            painter.drawText(self.rect(), Qt.AlignCenter, 'Waiting for GPS')
            return
        count = 2 ** self.zoom
        lat = math.radians(max(-85, min(85, point.latitude)))
        cx, cy = self.width() // 2, self.height() // 2
        left = round((point.longitude + 180) / 360 * count * 256) - cx
        top = round((1 - math.asinh(math.tan(lat)) / math.pi) * count * 128) - cy
        for x in range(left // 256, (left + self.width() - 1) // 256 + 1):
            for y in range(top // 256, (top + self.height() - 1) // 256 + 1):
                if not 0 <= y < count:
                    continue
                key = f'{self.zoom}/{x % count}/{y}.png'
                if key in self.tiles:
                    image = self.tiles[key]
                    if image.isNull():
                        painter.drawText(x*256-left+10, y*256-top+120, 'Map unavailable')
                    else:
                        painter.drawPixmap(x*256-left, y*256-top, image)
                elif key not in self.pending:
                    self.request(key)
        painter.setPen(QPen(Qt.white, 3))
        painter.setBrush(QColor('#e94839'))
        painter.drawEllipse(QPointF(cx, cy), 7, 7)
