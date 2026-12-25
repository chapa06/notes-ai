"""
CLI wrapper around AudioProcessor for transcribing a single audio file
from the Node.js backend. Logs go to stderr; JSON result goes to stdout.
"""
import json
import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s: %(message)s",
    stream=sys.stderr,
)

from transcriber import AudioProcessor


def main() -> None:
    if len(sys.argv) < 2:
        sys.stderr.write("Usage: python transcribe_cli.py <audio_file_path>\n")
        sys.exit(2)

    file_path = sys.argv[1]
    processor = AudioProcessor()
    text = processor.transcribe(file_path)
    sys.stdout.write(json.dumps({"text": text}, ensure_ascii=False))


if __name__ == "__main__":
    main()
