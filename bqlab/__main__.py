"""Allow `python -m bqlab`."""

from bqlab.app import main

if __name__ == "__main__":
    raise SystemExit(main())
