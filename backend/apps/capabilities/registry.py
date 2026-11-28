import re
from collections.abc import Iterable
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter

CODE = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")


@dataclass(frozen=True, slots=True)
class Module:
    code: str
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Feature:
    code: str
    module: str
    dependencies: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()


def _index(definitions):
    result = {}
    for definition in definitions:
        code = definition.code
        if not CODE.fullmatch(code) or code in result:
            raise ValueError(f"Invalid or duplicate capability code: {code}")
        result[code] = definition
    return result


def _validate_graph(graph):
    nodes = graph.keys()
    for code, dependencies in graph.items():
        if missing := set(dependencies) - nodes:
            raise ValueError(f"Unknown dependencies for {code}: {sorted(missing)}")
    try:
        tuple(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError("Capability dependencies contain a cycle.") from exc


class CapabilityRegistry:
    def __init__(self, modules: Iterable[Module], features: Iterable[Feature]):
        self._modules = _index(modules)
        self._features = _index(features)
        _validate_graph({code: item.dependencies for code, item in self._modules.items()})
        _validate_graph({code: item.dependencies for code, item in self._features.items()})
        for feature in self._features.values():
            if feature.module not in self._modules:
                raise ValueError(f"Unknown module for {feature.code}: {feature.module}")
            if any(
                not CODE.fullmatch(permission) or permission.count(".") != 1
                for permission in feature.permissions
            ):
                raise ValueError(f"Invalid permission binding for {feature.code}")

    def validate_configuration(self, modules, features):
        enabled_modules, enabled_features = frozenset(modules), frozenset(features)
        if enabled_modules - self._modules.keys() or enabled_features - self._features.keys():
            raise ValueError("Configuration contains unknown capabilities.")
        for code in enabled_modules:
            if set(self._modules[code].dependencies) - enabled_modules:
                raise ValueError(f"Missing module dependencies for {code}")
        for code in enabled_features:
            feature = self._features[code]
            if (
                feature.module not in enabled_modules
                or set(feature.dependencies) - enabled_features
            ):
                raise ValueError(f"Missing feature dependencies or module for {code}")
        return enabled_modules, enabled_features
