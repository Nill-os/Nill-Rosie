class Extension:
    """Base extension class for agent-zero hooks."""

    def __init__(self, agent=None, context=None, **kwargs):
        self.agent = agent
        self.context = context
        for k, v in kwargs.items():
            setattr(self, k, v)