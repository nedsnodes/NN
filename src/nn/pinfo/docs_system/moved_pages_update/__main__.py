import sys

from nn.pinfo.docs_system.moved_pages_update.moved_pages_update import main, stop_on_sigterm

if __name__ == "__main__":
    stop_on_sigterm()
    sys.exit(main(sys.argv[1:]))
