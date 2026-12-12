import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from PySide6.QtWidgets import QApplication
from dashboard import recordings
from viewer import Viewer, run


class DashboardTests(unittest.TestCase):
    def test_pair_playback(self):
        app = QApplication.instance() or QApplication([])
        def wait_for(condition):
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                app.processEvents()
                if condition():
                    return
                time.sleep(.01)
            self.fail("Playback condition timed out")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            front = Path(folder) / '20260101_120000_INF_F_N.mp4'
            rear = Path(folder) / '20260101_120000_INF_R_N.mp4'
            following = Path(folder) / '20260101_120006_INF_F_N.mp4'
            for path, rate in [(front, 30), (rear, 15)]:
                result = run(['-f', 'lavfi', '-i', f'testsrc2=size=640x360:rate={rate}',
                              '-t', '6', '-c:v', 'libx264', '-preset', 'ultrafast', str(path)])
                self.assertEqual(result.returncode, 0, result.stderr)
            shutil.copyfile(front, following)
            window = Viewer()
            window.queue = recordings(folder)
            self.assertEqual(window.queue, [(front, rear), (following, None)])
            try:
                window.select_clip(0)
                wait_for(lambda: window.rear.position() > 100 and window.player.position() > 100)
                window.player.pause()
                window.player.setPosition(2500)
                wait_for(lambda: abs(window.rear.position()-2500) < 150)
                wait_for(lambda: window.video.item.videoSink().videoFrame().isValid())
                self.assertEqual(window.video.item.videoSink().videoFrame().toImage().width(), 640)
                window.player.setPlaybackRate(1.5)
                self.assertEqual(window.rear.playbackRate(), 1.5)
                window.player.setPosition(5000)
                window.player.play()
                wait_for(lambda: window.index == 1 and not window.loading)
                self.assertTrue(window.back.isHidden())
            finally:
                window.player.stop()
                window.rear.stop()
                wait_for(lambda: not window.workers)
                window.close()
