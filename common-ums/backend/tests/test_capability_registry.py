import pytest
from apps.capabilities.registry import CapabilityRegistry, Feature, Module


def test_configuration_requires_module_and_feature_dependencies():
    registry = CapabilityRegistry(
        [Module("base"), Module("reports", ("base",))],
        [
            Feature("reports.csv", "reports"),
            Feature("reports.scheduled", "reports", ("reports.csv",)),
        ],
    )
    with pytest.raises(ValueError, match="module dependencies"):
        registry.validate_configuration(["reports"], [])
    with pytest.raises(ValueError, match="feature dependencies"):
        registry.validate_configuration(["base", "reports"], ["reports.scheduled"])
    with pytest.raises(ValueError, match="unknown"):
        registry.validate_configuration(["unknown"], [])
    assert registry.validate_configuration(
        ["base", "reports"], ["reports.csv", "reports.scheduled"]
    ) == ({"base", "reports"}, {"reports.csv", "reports.scheduled"})


@pytest.mark.parametrize(
    ("modules", "features", "message"),
    [
        ([Module("a", ("b",))], [], "Unknown dependencies"),
        ([Module("a"), Module("a")], [], "duplicate"),
        ([Module("a", ("b",)), Module("b", ("a",))], [], "cycle"),
        ([Module("a")], [Feature("b", "a", ("b",))], "cycle"),
        ([Module("a")], [Feature("b", "a", permissions=("invalid",))], "permission"),
        ([], [Feature("b", "a")], "Unknown module"),
    ],
)
def test_invalid_registry_is_rejected(modules, features, message):
    with pytest.raises(ValueError, match=message):
        CapabilityRegistry(modules, features)
