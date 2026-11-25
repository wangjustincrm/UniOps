"""uniops_assistant_query.doc_numbers, under the name the assistant's code has it by."""
import sys

from uniops_assistant_query import doc_numbers as _moved

sys.modules[__name__] = _moved
