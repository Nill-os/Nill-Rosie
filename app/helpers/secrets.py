# secrets submodule for agent-zero extensions
import re


ALIAS_PATTERN = re.compile(r"\{([A-Z][A-Z0-9_]+)\}")


class SecretsManager:
    def __init__(self, context):
        self.context = context

    def load_secrets(self):
        return {}


def get_secrets_manager(context):
    return SecretsManager(context)