import sys

sys.dont_write_bytecode = True  # new __pycache__ folders in the checkout that is renamed would keep its old folders from getting empty

from nn.tools.meta_tools.rename_or_move_everywhere.rename_or_move_everywhere__cli import run_rename_or_move_everywhere_cli

sys.exit(run_rename_or_move_everywhere_cli())
