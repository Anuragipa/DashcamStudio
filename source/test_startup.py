"""Playback readiness and map URL regressions; no browser is launched."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from PySide6.QtMultimedia import QMediaPlayer
from telemetry import Point
from viewer import Viewer, configure, google_maps_url

class StartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        configure(cls.app)
    def pump(self, predicate, seconds=3):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            self.app.processEvents()
            if predicate():return
            time.sleep(.005)
        self.fail('Timed out waiting for readiness')
    def test_gps_before_playback_and_diagnostics(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'clip.mp4';path.write_bytes(b'fixture')
            points=[Point(0,10.25,20.25,2),Point(1,10.25,20.25,1)]
            def slow_track(_):time.sleep(.1);return points
            def slow_probe(*args,**kwargs):time.sleep(.6);return SimpleNamespace(stderr='probe done')
            window=Viewer()
            with patch('viewer.read_vueroid',side_effect=slow_track),patch('viewer.run',side_effect=slow_probe):
                window.load(str(path))
                self.assertTrue(window.loading)
                self.assertFalse(window.play_button.isEnabled())
                self.assertNotEqual(window.player.playbackState(),QMediaPlayer.PlayingState)
                self.pump(lambda:not window.loading)
                self.assertEqual(window.initial_speed,'2.0 km/h')
                self.assertIsNotNone(window.map.current)
                self.assertEqual(window.report,'Reading video codec details…')
                self.assertTrue(window.play_button.isEnabled())
                self.pump(lambda:not window.workers)
            window.close()
    def test_google_maps_current_coordinate(self):
        point=Point(0,10.5,20.5,61)
        url=google_maps_url(point)
        self.assertTrue(url.startswith('https://www.google.com/maps/search/?api=1&query='))
        self.assertIn('10.5000000%2C20.5000000',url)
        window=Viewer();window.map.current=point
        with patch('viewer.QDesktopServices.openUrl',return_value=True) as opened:
            window.street_map()
            self.assertEqual(opened.call_args.args[0].toString(),url)
        window.close()

if __name__=='__main__':unittest.main()
