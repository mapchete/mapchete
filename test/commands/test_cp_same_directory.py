import numpy as np
import pytest
import rasterio

from mapchete.commands import cp
from mapchete.formats.tools import dump_metadata
from mapchete.path import MPath
from mapchete.tile import BufferedTilePyramid


@pytest.mark.parametrize("alias", ["source", "source/../source"])
@pytest.mark.parametrize("overwrite", [False, True])
def test_cp_same_directory(tmp_path, alias, overwrite):
    src = MPath(str(tmp_path)) / "source"
    metadata = src / "metadata.json"
    metadata.write_json(
        dump_metadata(dict(grid="mercator", format="GTiff", bands=1, dtype="uint8"))
    )
    tile = BufferedTilePyramid("mercator").tile(0, 0, 0)
    path = src / "0/0/0.tif"
    path.parent.makedirs()
    with rasterio.open(
        str(path),
        "w",
        driver="GTiff",
        count=1,
        dtype="uint8",
        width=tile.width,
        height=tile.height,
        crs=tile.crs,
        transform=tile.transform,
    ) as dataset:
        dataset.write(np.full(tile.shape, 42, dtype="uint8"), 1)
    original = (tmp_path / "source/0/0/0.tif").read_bytes()
    cp(src, str(tmp_path / alias), zoom=0, workers=1, overwrite=overwrite)
    assert (tmp_path / "source/0/0/0.tif").read_bytes() == original
