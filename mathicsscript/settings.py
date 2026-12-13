from typing import Final

from mathics.core.definitions import Definitions
from mathics.core.load_builtin import import_and_load_builtins
from mathics.settings import default_pymathics_modules
from mathics_scanner.load import load_mathics3_named_characters_json

NAMED_CHARACTERS: Final[dict] = load_mathics3_named_characters_json()


# Initialize definitions
extension_modules = default_pymathics_modules


# from mathics.timing import TimeitContextManager
# with TimeitContextManager("import_and_load_builtins()"):
#     import_and_load_builtins()

import_and_load_builtins()

definitions = Definitions(add_builtin=True, extension_modules=extension_modules)
