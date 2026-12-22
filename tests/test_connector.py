"""The connector's rules, called directly (scripts/try_connector.py runs it over the real protocol)."""
import json

import pytest

mcp_server = pytest.importorskip("writemachine.mcp_server")
from mcp.server.mcpserver.exceptions import ToolError


@pytest.fixture
def simulated(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "CONNECTION", tmp_path / "connection.json")
    monkeypatch.setattr(mcp_server, "JOBS", tmp_path)
    mcp_server.S.thread = None
    mcp_server.connect(backend="simulate")
    return mcp_server


def test_connect_is_remembered(simulated, tmp_path):
    assert json.loads((tmp_path / "connection.json").read_text())["backend"] == "simulate"
    assert simulated.machine_status()["connected"] and not simulated.machine_status()["homed"]


def test_nothing_moves_before_homing(simulated):
    with pytest.raises(ToolError, match="home first"):
        simulated.move_to(10, 10)
    with pytest.raises(ToolError, match="home first"):
        simulated.pen(True)
    assert simulated.S.sim_port.sent == []


def test_moves_stay_inside_the_travel(simulated):
    simulated.home()
    with pytest.raises(ToolError, match="outside the travel"):
        simulated.move_to(500, 10)
    simulated.move_to(100, 50)
    assert simulated.S.sim_port.sent[-2:] == [simulated._old_plotter().up, "G0 X100.00 Y50.00 F6000"]      # pen lifted before it travels


def test_unknown_job_and_wrong_machine_are_refused_with_a_reason(simulated):
    simulated.home()
    with pytest.raises(ToolError, match="prepare_text first"):
        simulated.write_page(name="nothing")
    with pytest.raises(ToolError, match="rebuilt machine"):
        simulated.turn_page()
    with pytest.raises(ToolError, match="backend must be"):
        simulated.connect(backend="laser")
