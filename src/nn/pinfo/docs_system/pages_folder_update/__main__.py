import sys

from nn.pinfo.docs_system.pages_folder_update.pages_folder_update__cli import run_pages_folder_update_cli, stop_on_sigterm

if __name__ == "__main__":
    stop_on_sigterm()
    sys.exit(run_pages_folder_update_cli())
