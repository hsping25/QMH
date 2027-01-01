"""Allow `python3 -m qmh` from a source checkout without an install."""

import os

__path__ = [os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "src", "qmh")]
