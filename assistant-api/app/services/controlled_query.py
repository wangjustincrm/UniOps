"""uniops_assistant_query.engine, under the name the assistant's code has it by. Only its
rules about a query are used here (periods, limits, operators): nothing is executed."""
import sys

from uniops_assistant_query import engine as _moved

sys.modules[__name__] = _moved
