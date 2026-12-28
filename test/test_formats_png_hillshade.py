#!/usr/bin/env python
"""Test PNG_hillshade as process output."""

import os
import shutil

import numpy as np
import numpy.ma as ma
import pytest
import rasterio
from rasterio.io import MemoryFile

from mapchete.cli.mapchete.serve import create_app
from mapchete.formats.default import png_hillshade
from mapchete.io import MPath
from mapchete.tile import BufferedTilePyramid


def test_output_data(mp_tmpdir):
    """Check PNG_hillshade as output data."""
    output_params = dict(
        grid="geodetic",
        format="PNG_hillshade",
        path=mp_tmpdir,
        pixelbuffer=0,
        metatiling=1,
    )
    output = png_hillshade.OutputDataWriter(output_params)
    assert output.path == mp_tmpdir
    assert output.file_extension == ".png"
    tp = BufferedTilePyramid("geodetic")
    tile = tp.tile(5, 5, 5)
    # get_path
    assert output.get_path(tile) == os.path.join(*[mp_tmpdir, "5", "5", "5" + ".png"])
    # prepare_path
    try:
        temp_dir = os.path.join(*[mp_tmpdir, "5", "5"])
        output.prepare_path(tile)
        assert os.path.isdir(temp_dir)
        # create again to ensure, no OSError is being thrown
        output.prepare_path(tile)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    # profile
    assert isinstance(output.profile(tile), dict)
    # write full array
    try:
        data = np.ones(tile.shape) * 128
        output.write(tile, data)
        # tiles_exist
        assert output.tiles_exist(tile)
        # read
        data = output.read(tile)
        assert isinstance(data, np.ndarray)
        assert not data.mask.any()
    finally:
        shutil.rmtree(mp_tmpdir, ignore_errors=True)
    # write half masked array
    try:
        half_shape = (tile.shape[0], tile.shape[1] // 2)
        data = ma.masked_array(
            data=np.ones(tile.shape) * 128,
            mask=np.concatenate([np.zeros(half_shape), np.ones(half_shape)], axis=1),
        )
        output.write(tile, data)
        # tiles_exist
        assert output.tiles_exist(tile)
        # read
        data = output.read(tile)
        assert isinstance(data, np.ndarray)
        assert not data.mask.all()
        assert data.mask.any()
    finally:
        shutil.rmtree(mp_tmpdir, ignore_errors=True)

    # old_band_num
    output_params.update(old_band_num=True)
    output = png_hillshade.OutputDataWriter(output_params)
    tp = BufferedTilePyramid("geodetic")
    tile = tp.tile(5, 5, 5)
    try:
        data = np.ones(tile.shape) * 128
        output.write(tile, data)
        # tiles_exist
        assert output.tiles_exist(tile)
        # read
        data = output.read(tile)
        assert isinstance(data, np.ndarray)
        assert not data.mask.any()
    finally:
        shutil.rmtree(mp_tmpdir, ignore_errors=True)
    # empty
    empty = output.empty(tile)
    assert isinstance(empty, ma.MaskedArray)
    assert empty.dtype == np.uint8
    assert not empty.any()
    # read non-existing file
    data = output.read(tile)
    assert data.mask.all()
    # writing an empty tile skips file creation
    output.write(tile, empty)
    assert not output.tiles_exist(tile)


@pytest.mark.parametrize("old_band_num", [None, False, True])
def test_roundtrip_and_for_web(mp_tmpdir, old_band_num):
    """First web render, disk PNG, and subsequent web render from read() match."""
    output_params = dict(
        grid="mercator",
        format="PNG_hillshade",
        path=MPath(mp_tmpdir),
        pixelbuffer=0,
        metatiling=1,
    )
    if old_band_num is not None:
        output_params["old_band_num"] = old_band_num

    output = png_hillshade.OutputDataWriter(output_params)
    expected_bands = 4 if old_band_num else 2
    assert output.profile()["count"] == expected_bands

    tp = BufferedTilePyramid("mercator")
    tile = tp.tile(5, 5, 5)
    values = np.full(tile.shape, 100, dtype=np.uint8)
    values[0, :6] = [0, 1, 127, 128, 254, 255]
    mask = np.zeros(tile.shape, dtype=bool)
    mask[0, 6] = True
    hill = ma.masked_array(values, mask=mask)

    # First load (direct from process output) and disk write
    mem1, mime1 = output.for_web(hill)
    assert mime1 == "image/png"
    with mem1.open() as src:
        web1 = src.read()
    output.write(tile, hill)
    with rasterio.open(output.get_path(tile)) as src:
        disk = src.read()

    # Subsequent load (read from disk, then encode for_web)
    read_back = output.read(tile)
    mem2, mime2 = output.for_web(read_back)
    assert mime2 == "image/png"
    with mem2.open() as src:
        web2 = src.read()

    assert disk.shape[0] == expected_bands
    assert np.array_equal(disk, web1)
    assert np.array_equal(web1, web2)
    # Unmasked values [0, 1, 127, 128, 254] round-trip exactly (including h=0 -> alpha=255)
    assert np.array_equal(
        read_back.data[0, :5], np.array([0, 1, 127, 128, 254], dtype=np.uint8)
    )
    assert not read_back.mask[0, :5].any()
    # Fully bright (255) and masked pixels both round-trip as transparent/masked
    assert read_back.mask[0, 5]
    assert read_back.mask[0, 6]


def test_serve_first_and_subsequent_loads_identical(tmp_path):
    """mapchete serve returns identical PNG_hillshade bytes on first and second requests."""
    dem_path = tmp_path / "dem.tif"
    out_dir = tmp_path / "out"
    mch_path = tmp_path / "hill.mapchete"

    tp = BufferedTilePyramid("mercator")
    tile = tp.tile(8, 80, 125)
    yy, xx = np.mgrid[0:256, 0:256].astype(np.float32)
    dem = (np.sin(xx / 15.0) * np.cos(yy / 15.0) * 5000.0 + 1000.0).astype(np.float32)
    dem[:20, :20] = -9999.0
    with rasterio.open(
        dem_path,
        "w",
        driver="GTiff",
        height=256,
        width=256,
        count=1,
        dtype="float32",
        crs=tile.crs,
        transform=tile.affine,
        nodata=-9999.0,
    ) as dst:
        dst.write(dem, 1)

    mch_path.write_text(
        f"""process: mapchete.processes.hillshade
zoom_levels:
    min: 8
    max: 8
input:
    dem: {dem_path}
output:
    format: PNG_hillshade
    path: {out_dir}
    pixelbuffer: 0
pyramid:
    grid: mercator
""",
        encoding="utf-8",
    )

    app = create_app(mapchete_files=[str(mch_path)], mode="continue", debug=True)
    client = app.test_client()
    url = f"/wmts_simple/1.0.0/hill/default/g/{tile.zoom}/{tile.row}/{tile.col}.png"

    first = client.get(url)
    second = client.get(url)
    assert first.status_code == 200
    assert second.status_code == 200

    with MemoryFile(first.data) as mf1, mf1.open() as src1:
        img1 = src1.read()
    with MemoryFile(second.data) as mf2, mf2.open() as src2:
        img2 = src2.read()
    disk_file = out_dir / str(tile.zoom) / str(tile.row) / f"{tile.col}.png"
    with rasterio.open(disk_file) as src_disk:
        disk = src_disk.read()

    assert np.array_equal(disk, img1)
    assert np.array_equal(img1, img2)


def test_read_legacy_nodata_255_preserves_zero_hillshade(mp_tmpdir):
    """Pre-existing PNGs written with nodata=255 still decode alpha=255 as hillshade 0."""
    output = png_hillshade.OutputDataWriter(
        dict(
            grid="mercator",
            format="PNG_hillshade",
            path=MPath(mp_tmpdir),
            pixelbuffer=0,
            metatiling=1,
        )
    )
    tile = BufferedTilePyramid("mercator").tile(5, 5, 5)
    out_path = output.get_path(tile)
    output.prepare_path(tile)

    legacy_png = np.zeros((2, *tile.shape), dtype=np.uint8)
    legacy_png[1, 0, :4] = [255, 254, 127, 0]
    profile = dict(output.profile(tile), nodata=255)
    profile["transform"] = profile.pop("affine")
    with rasterio.open(out_path, "w", **profile) as dst:
        dst.write(legacy_png)

    read_back = output.read(tile)
    assert np.array_equal(read_back.data[0, :3], np.array([0, 1, 128], dtype=np.uint8))
    assert not read_back.mask[0, :3].any()
    assert read_back.mask[0, 3]


@pytest.mark.integration
def test_s3_write_output_data(mp_s3_tmpdir):
    """Write and read output."""
    output_params = dict(
        grid="geodetic",
        format="PNG_hillshade",
        path=mp_s3_tmpdir,
        pixelbuffer=0,
        metatiling=1,
    )
    output = png_hillshade.OutputDataWriter(output_params)
    assert output.path == mp_s3_tmpdir
    assert output.file_extension == ".png"
    tp = BufferedTilePyramid("geodetic")
    tile = tp.tile(5, 5, 5)
    # get_path
    assert output.get_path(tile) == os.path.join(
        *[mp_s3_tmpdir, "5", "5", "5" + ".png"]
    )
    # profile
    assert isinstance(output.profile(tile), dict)
    # write full array
    data = np.ones(tile.shape) * 128
    output.write(tile, data)
    # tiles_exist
    assert output.tiles_exist(tile)
    # read
    data = output.read(tile)
    assert isinstance(data, np.ndarray)
    assert not data.mask.any()
