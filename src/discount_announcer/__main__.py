import sys

from discount_announcer.job import main as run_announcer
from discount_announcer.poll_ratings import main as run_poll_ratings


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "poll-ratings":
        return run_poll_ratings(argv[1:])
    return run_announcer(argv)


raise SystemExit(main())
