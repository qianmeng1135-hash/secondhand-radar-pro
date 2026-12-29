"""Share temporary synthetic pages across tests; never read a real saved page."""
import atexit
from contextlib import ExitStack

from radar.smoke_fixtures import corpus

_stack = ExitStack()
atexit.register(_stack.close)
EXAMPLES = _stack.enter_context(corpus())
OFFERS = EXAMPLES / "offers"
PUBLIC = EXAMPLES / "topics"
ARCHIVE = EXAMPLES / "lots"
