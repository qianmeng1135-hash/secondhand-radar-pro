"""UTF-8 logs for command-line tools, even when Windows redirects an ANSI stream."""
import io
import sys


def configure_output():
    # Python uses an ANSI code page for redirected Windows pipes unless UTF-8
    # mode was requested. Leave interactive consoles, GUI streams and in-process
    # capture objects alone. Reconfigure only standard text file wrappers.
    for stream in (sys.stdout,sys.stderr):
        if (isinstance(stream,io.TextIOWrapper) and not stream.closed
                and not stream.isatty() and stream.encoding.lower() not in ('utf-8','utf8')):
            stream.reconfigure(encoding='utf-8',errors='backslashreplace')
