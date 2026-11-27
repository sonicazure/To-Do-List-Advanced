"""One portable root; never import personal data from other installations."""
import os
from pathlib import Path
PRODUCT_ROOT=Path(__file__).resolve().parent.parent
DATA_ROOT=Path(os.environ.get('STICKY_TRANSLATOR_DATA_DIR') or PRODUCT_ROOT/'data').expanduser().resolve()
CONFIG_ROOT=PRODUCT_ROOT/'config'
RESOURCES=PRODUCT_ROOT/'resources'
ENGINE_ROOT=PRODUCT_ROOT/'app/engine'
