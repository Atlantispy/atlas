"""Exact component and token-pair counting for spatial partition queries."""


class PairQueryCounter:
    """Count components and cumulative token multiplicities sum_g m_g*(m_g+1)//2."""

    __slots__ = ('count', 'pair_sum', '_contiguous', '_groups')

    def __init__(self, *, contiguous=False):
        self.count = 0
        self.pair_sum = 0
        self._contiguous = bool(contiguous)
        self._groups = {}

    def add_component(self):
        self.count += 1

    def add_token(self, token):
        groups = self._groups
        k = groups.get(token, 0)
        self.pair_sum += k + 1
        groups[token] = k + 1

    def end_scope(self):
        if self._contiguous:
            self._groups.clear()

    def add_owned_components(self, components, resolve_token):
        tokens = {}
        for part in components:
            self.add_component()
            for name, _ in part['constraints']:
                token = tokens.get(name)
                if token is None:
                    token = resolve_token(name)
                    tokens[name] = token
                self.add_token(token)
