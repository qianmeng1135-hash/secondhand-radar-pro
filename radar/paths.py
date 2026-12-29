from pathlib import Path
import os
import sys


def resource(path):
    return Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent.parent))/path


def user_data(demo=False):
    root=Path(os.environ.get('LOCALAPPDATA',str(Path.home()/'.local/share')))/'SecondhandRadarPro'
    return root/('demo' if demo else 'real')
