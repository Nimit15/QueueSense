from copy import deepcopy

from queuesense.shadow.passport import PassportAuditor


def test_eight(config):
    auditor = PassportAuditor(config)
    result = auditor.run()
    assert len(result) == 8 and all(result.values())
    assert not auditor.missing_network_links()


def test_missing_south(config):
    links = deepcopy(config.simulation.receiving_links)
    del links["J2"]["south"]
    assert not PassportAuditor(config, links).run()["topology"]


def test_inverted(config):
    c = config.controllers
    bad = c.selector_v2.model_copy(update={"link_soft_threshold": 0.9})
    altered = config.model_copy(
        update={"controllers": c.model_copy(update={"selector_v2": bad})}
    )
    assert not PassportAuditor(altered).run()["hysteresis"]
