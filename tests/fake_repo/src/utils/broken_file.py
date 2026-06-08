"""
This file has a deliberate syntax error.
Used to test that the analyzer handles broken files gracefully.
"""

import os
from typing import List


def valid_function_before_error():
    """This function is fine."""
    return 42


# --- Syntax error below ---

class BrokenClass:
    def method(self):
        if True
            print("missing colon above makes this a SyntaxError")
