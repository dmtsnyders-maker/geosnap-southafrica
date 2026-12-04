"""Run every teaching notebook top to bottom against the SYNTHETIC demo files, so a broken cell fails CI."""
from pathlib import Path

import pytest

nbformat = pytest.importorskip("nbformat")
nbclient = pytest.importorskip("nbclient")
pytest.importorskip("folium")
pytest.importorskip("mapclassify")

NOTEBOOKS = sorted((Path(__file__).parents[1] / "examples" / "teaching").glob("*.ipynb"))


@pytest.fixture(scope="module")
def demo_dir(tmp_path_factory):
    from fake_demo import make_fake_demo
    return make_fake_demo(tmp_path_factory.mktemp("demo"))


@pytest.mark.parametrize("path", NOTEBOOKS, ids=lambda p: p.stem)
def test_notebook_runs(path, demo_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("GEOSNAP_SA_DEMO_DIR", str(demo_dir))
    monkeypatch.setenv("MPLBACKEND", "Agg")
    nb = nbformat.read(path, as_version=4)
    nbclient.NotebookClient(nb, timeout=300, kernel_name="python3",
                            resources={"metadata": {"path": str(tmp_path)}}).execute()
