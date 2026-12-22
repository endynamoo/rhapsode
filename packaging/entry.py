"""PyInstaller entry point (kept outside the package for clean imports)."""
import os
import sys

if "--check-librarian" in sys.argv:
    # The build runs this on the frozen app: one Librarian question through the real
    # graph, in a throwaway data folder, reported as JSON to the file named next.
    from murmur.librarian.selfcheck import main as check_librarian_main

    raise SystemExit(check_librarian_main(sys.argv[sys.argv.index("--check-librarian") + 1:]))

if os.environ.get("MURMUR_ENGINE_ONLY") == "1" or "--engine" in sys.argv:
    from murmur.engine_api import main as engine_main

    raise SystemExit(engine_main())

from murmur.desktop import main

if __name__ == "__main__":
    raise SystemExit(main())
