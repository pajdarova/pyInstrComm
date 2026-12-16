"""``python -m pyinstrcomm ADDRESS|list [options]`` starts a console."""
import sys

from .instrcomm import console

console(sys.argv[1:])
