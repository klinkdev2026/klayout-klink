"""Exact batch resizing using real KLayout geometry."""

from contextlib import nullcontext
from pathlib import Path
import sys

import pytest

pytest.importorskip("klayout.db")

import pya

PLUGIN = Path(__file__).resolve().parents[2] / "klink_plugin/python"
sys.path.insert(0, str(PLUGIN))

from klink_server.methods import modify_m
from klink_server.errors import RpcError, ErrorCode

A = (0, 0, 400, 1000)
B = (430, 0, 830, 1000)
C = (1000, 0, 1400, 1000)
AN = (0, 0, 345, 1000)
BN = (485, 0, 830, 1000)


@pytest.fixture
def geometry(monkeypatch):
    ly = pya.Layout()
    ly.dbu = 0.001
    cell = ly.create_cell("TEST")
    li = ly.layer(1, 0)
    shapes = cell.shapes(li)
    transactions = []

    for i, bbox in enumerate([A, B, C]):
        s = shapes.insert(pya.Box(*bbox))
        s.set_property(1, str(i))

    monkeypatch.setattr(
        modify_m, "_active_layout",
        lambda: (None, None, ly)
    )

    def transaction(*args):
        transactions.append(args)
        return nullcontext()

    monkeypatch.setattr(modify_m, "auto_txn", transaction)

    def call(edits, dry_run=False):
        return modify_m.shape_resize_boxes({
            "cell": "TEST",
            "layer_index": li,
            "edits": edits,
            "dry_run": dry_run
        }, None)

    def snapshot():
        return sorted(
            (s.property(1), s.box.left, s.box.bottom,
             s.box.right, s.box.top)
            for s in shapes.each()
        )

    return call, snapshot, shapes, transactions


def edit(old, new, count=1):
    return {
        "original_bbox_dbu": list(old),
        "new_bbox_dbu": list(new),
        "expected_count": count
    }


def test_dry_run(geometry):
    call, snapshot, _, tx = geometry
    before = snapshot()
    result = call([edit(A, AN)], True)
    assert result["matched"] == 1
    assert result["resized"] == 0
    assert snapshot() == before
    assert tx == []


def test_batch_preserves_properties_and_neighbors(geometry):
    call, snapshot, _, tx = geometry
    result = call([edit(A, AN), edit(B, BN)])
    assert result["resized"] == 2
    assert snapshot() == [
        ("0", *AN), ("1", *BN), ("2", *C)
    ]
    assert len(tx) == 1


def test_swap_preserves_target_identity(geometry):
    call, snapshot, _, _ = geometry
    call([edit(A, B), edit(B, A)])
    assert snapshot() == [
        ("0", *B), ("1", *A), ("2", *C)
    ]


@pytest.mark.parametrize("invalid, code", [
    (
        edit((9000, 0, 9400, 1000), AN),
        ErrorCode.NOT_FOUND
    ),
    (
        edit(B, (830, 0, 430, 1000)),
        ErrorCode.BAD_PARAMS
    ),
    (
        edit(A, AN),
        ErrorCode.BAD_PARAMS
    ),
])
def test_invalid_batch_is_not_applied(geometry, invalid, code):
    call, snapshot, _, tx = geometry
    before = snapshot()

    with pytest.raises(RpcError) as exc:
        call([edit(A, AN), invalid])

    assert exc.value.code == code
    assert snapshot() == before
    assert tx == []


def test_duplicates_require_explicit_count(geometry):
    call, snapshot, shapes, tx = geometry

    s = shapes.insert(pya.Box(*A))
    s.set_property(1, "duplicate")

    before = snapshot()

    with pytest.raises(RpcError) as exc:
        call([edit(A, AN)])

    assert exc.value.code == ErrorCode.BAD_PARAMS
    assert snapshot() == before
    assert tx == []

    result = call([edit(A, AN, 2)])
    assert result["resized"] == 2
    assert shapes.size() == 4

    assert ("0", *AN) in snapshot()
    assert ("duplicate", *AN) in snapshot()


def test_stale_target_rejected(geometry):
    call, snapshot, _, _ = geometry

    call([edit(A, AN)])
    before = snapshot()

    with pytest.raises(RpcError) as exc:
        call([edit(A, AN)])

    assert exc.value.code == ErrorCode.NOT_FOUND
    assert snapshot() == before
