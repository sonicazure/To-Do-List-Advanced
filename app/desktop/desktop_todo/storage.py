"""Persistent data belongs only to this installation, or an explicit override."""
import os
from product_paths import DATA_ROOT
DATA_DIR=os.environ.get('DESKTOP_STICKY_LAB_DATA_DIR') or str(DATA_ROOT/'todo')
os.makedirs(DATA_DIR,exist_ok=True)
