"""Exact-integer boundaries: fractional/boolean config values must not truncate."""

from __future__ import annotations

import pytest

from axiomize.advanced_diagnostics import stopping_decision
from axiomize.application.general_services import model_validate_service
from axiomize.application.surrogate_services import model_surrogate_service
from axiomize.general_engine import simulate_model
from axiomize.model_ir import ModelIR, SolverSpec
from axiomize.reasoning.reliability import ReliabilityBin, brier_score, reliability_bins
from axiomize.server.rest_server import start_server


def _model(payload: dict) -> ModelIR:
    return ModelIR.from_dict({"schema_version": "1.0", "domain": "general", **payload})


def _pde_model(grid_points: object) -> ModelIR:
    return _model({
        "name": "reaction-diffusion",
        "family": "pde",
        "variables": [{"name": "u", "initial": 1.0}],
        "parameters": [{"name": "k", "value": 0.5}],
        "equations": [{"target": "u", "expression": "-k*u", "kind": "derivative"}],
        "metadata": {
            "pde": {
                "grid_points": grid_points,
                "space_span": [0.0, 1.0],
                "diffusion": {"u": 0.1},
                "boundary_conditions": {
                    "u": {
                        "left": {"type": "neumann", "value": 0.0},
                        "right": {"type": "neumann", "value": 0.0},
                    }
                },
            }
        },
    })


def test_solver_max_steps_rejects_fractional_value() -> None:
    with pytest.raises(ValueError, match="solver.max_steps"):
        SolverSpec.from_dict({"max_steps": 10.9})


def test_solver_max_steps_rejects_boolean() -> None:
    with pytest.raises(ValueError, match="solver.max_steps"):
        SolverSpec.from_dict({"max_steps": True})


def test_pde_grid_points_rejects_fractional_value() -> None:
    with pytest.raises(ValueError, match=r"pde\.grid_points"):
        simulate_model(_pde_model(8.9), t_span=(0.0, 1.0), points=25)


def test_surrogate_service_rejects_fractional_degree() -> None:
    with pytest.raises(ValueError, match="degree"):
        model_surrogate_service({"mode": "fit", "degree": 2.9})


def test_surrogate_service_rejects_missing_seed() -> None:
    with pytest.raises(ValueError, match="seed must be an integer"):
        model_surrogate_service({"mode": "fit", "seed": None})


def test_validate_service_rejects_fractional_seed() -> None:
    payload = _pde_model(10).to_dict()
    with pytest.raises(ValueError, match="seed"):
        model_validate_service({"model_ir": payload, "seed": 1.9})


def test_rest_server_rejects_fractional_port() -> None:
    with pytest.raises(ValueError, match="port"):
        start_server(port=8765.9)


def test_brier_score_rejects_out_of_range_score() -> None:
    with pytest.raises(ValueError, match=r"scores must be in \[0, 1\]"):
        brier_score([2.0], [True])


def test_brier_score_rejects_nan_score() -> None:
    with pytest.raises(ValueError, match=r"scores must be in \[0, 1\]"):
        brier_score([float("nan")], [True])


def test_reliability_bins_rejects_fractional_n_bins() -> None:
    with pytest.raises(ValueError, match="n_bins"):
        reliability_bins([0.5], [True], n_bins=2.5)  # type: ignore[arg-type]


def test_reliability_bin_rejects_count_without_means() -> None:
    with pytest.raises(ValueError, match="ReliabilityBin"):
        ReliabilityBin(lower=0.0, upper=0.1, count=10, mean_score=None, accuracy=None)


def test_stopping_decision_rejects_fractional_patience() -> None:
    with pytest.raises(ValueError, match="patience"):
        stopping_decision([1.0, 0.5, 0.25, 0.125], patience=2.9)  # type: ignore[arg-type]
