"""
Special PNG process output for hillshades.

Writes inverted hillshade into alpha channel of black image, so that hillshade
can be used as overlay over other data.

output configuration parameters
-------------------------------

mandatory
~~~~~~~~~

path: string
    output directory

optional
~~~~~~~~

nodata: integer or float
    nodata value used for writing
"""

import logging
from typing import Literal, Optional, Dict, Any, Tuple

import numpy as np
import numpy.ma as ma
from rasterio.io import MemoryFile

from mapchete.errors import MapcheteNodataTile
from mapchete.formats import base
from mapchete.io import MPath
from mapchete.io.raster import (
    memory_file,
    prepare_array,
    read_raster_no_crs,
    write_raster_window,
    WritableRasterData,
)
from mapchete.tile import BufferedTile
from mapchete.validate import validate_values

logger = logging.getLogger(__name__)
METADATA = {"driver_name": "PNG_hillshade", "data_type": "raster", "mode": "w"}
PNG_DEFAULT_PROFILE = {"dtype": "uint8", "driver": "PNG", "count": 2, "nodata": 255}


class OutputDataReader(base.TileDirectoryOutputReader):
    """
    PNG_hillshade output class.

    Parameters
    ----------
    output_params : dictionary
        output parameters from Mapchete file

    Attributes
    ----------
    path : string
        path to output directory
    file_extension : string
        file extension for output files (.tif)
    output_params : dictionary
        output parameters from Mapchete file
    old_band_num : bool
        in prior versions, 4 channels (3x gray 1x alpha) were written, now
        2 channels (1x gray, 1x alpha)
    pixelbuffer : integer
        buffer around output tiles
    pyramid : ``tilematrix.TilePyramid``
        output ``TilePyramid``
    crs : ``rasterio.crs.CRS``
        object describing the process coordinate reference system
    srid : string
        spatial reference ID of CRS (e.g. "{'init': 'epsg:4326'}")
    """

    METADATA = METADATA
    path: MPath
    file_extension: Literal[".png"] = ".png"
    output_params: dict

    def __init__(self, output_params: dict, **kwargs):
        """Initialize."""
        super().__init__(output_params)
        self.path = output_params["path"]
        self.file_extension = ".png"
        self.output_params = dict(
            output_params,
            nodata=output_params.get("nodata", PNG_DEFAULT_PROFILE["nodata"]),
            dtype=PNG_DEFAULT_PROFILE["dtype"],
        )
        # Hillshade inputs use nodata=255 (bright/transparent), while the encoded
        # PNG stores inverted alpha where 0 is transparent and 255 is opaque shadow.
        self._profile = dict(PNG_DEFAULT_PROFILE, nodata=0)
        self.old_band_num = bool(output_params.get("old_band_num", False))
        if self.old_band_num:
            self._profile.update(count=4)
        self.output_params.update(dtype=self._profile["dtype"])

    def read(
        self, output_tile: BufferedTile, raise_if_empty: bool = False, **kwargs
    ) -> ma.MaskedArray:
        """
        Read existing process output.

        Parameters
        ----------
        output_tile : ``BufferedTile``
            must be member of output ``TilePyramid``

        Returns
        -------
        process output : ``BufferedTile`` with appended data
        """
        try:
            # PNG_hillshade stores inverted hillshade (255 - h) in the alpha band;
            # read raw values so opaque shadow (alpha == 255 -> h == 0) is not
            # masked by PNG_DEFAULT_PROFILE's nodata=255.
            alpha = np.asarray(
                ma.getdata(
                    read_raster_no_crs(
                        self.get_path(output_tile),
                        indexes=(4 if self.old_band_num else 2),
                    )
                ),
                dtype="uint8",
            )
            return ma.masked_array(
                data=(255 - alpha).astype("uint8"),
                mask=(alpha == 0),
                fill_value=PNG_DEFAULT_PROFILE["nodata"],
            )
        except FileNotFoundError:
            if raise_if_empty:  # pragma: no cover
                raise MapcheteNodataTile(
                    f"path {self.get_path(output_tile)} does not exist"
                )
            return self.empty(output_tile)

    def is_valid_with_config(self, config: dict) -> Literal[True]:
        """
        Check if output format is valid with other process parameters.

        Parameters
        ----------
        config : dictionary
            output configuration parameters

        Returns
        -------
        is_valid : bool
        """
        return validate_values(config, [("path", (str, MPath))])

    def profile(self, tile: Optional[BufferedTile] = None) -> Dict[str, Any]:
        """
        Create a metadata dictionary for rasterio.

        Parameters
        ----------
        tile : ``BufferedTile``

        Returns
        -------
        metadata : dictionary
            output profile dictionary used for rasterio.
        """
        dst_metadata = dict(self._profile)
        if tile is not None:
            dst_metadata.update(
                width=tile.width,
                height=tile.height,
                affine=tile.affine,
                driver="PNG",
                crs=tile.crs,
            )
        return dst_metadata

    def for_web(
        self, data: WritableRasterData
    ) -> Tuple[MemoryFile, Literal["image/png"]]:
        """
        Convert data to web output.

        Parameters
        ----------
        data : array

        Returns
        -------
        MemoryFile(), MIME type
        """
        return (
            memory_file(self._prepare_array(data), self.profile()),
            "image/png",
        )

    def empty(self, process_tile: BufferedTile) -> ma.MaskedArray:
        """
        Return empty data.

        Parameters
        ----------
        process_tile : ``BufferedTile``
            must be member of process ``TilePyramid``

        Returns
        -------
        empty data : array or list
            empty array with correct data type for raster data or empty list
            for vector data
        """
        return ma.masked_array(
            data=np.full(
                process_tile.shape,
                PNG_DEFAULT_PROFILE["nodata"],
                dtype=self._profile["dtype"],
            ),
            mask=np.ones(process_tile.shape, dtype=bool),
            fill_value=PNG_DEFAULT_PROFILE["nodata"],
        )

    def _prepare_array(self, data: WritableRasterData) -> ma.MaskedArray:
        hillshade = prepare_array(
            data,
            dtype="uint8",
            masked=True,
            nodata=self.output_params["nodata"],
        )[0]
        alpha = ma.filled(255 - hillshade, 0).astype("uint8", copy=False)
        zeros = np.zeros(alpha.shape, dtype="uint8")
        if self.old_band_num:
            stacked = np.stack([zeros, zeros, zeros, alpha])
        else:
            stacked = np.stack([zeros, alpha])
        return ma.masked_array(
            data=stacked,
            mask=np.broadcast_to(alpha == 0, stacked.shape).copy(),
            fill_value=0,
        )


class OutputDataWriter(base.OutputDataWriter, OutputDataReader):
    METADATA = METADATA

    def write(self, process_tile: BufferedTile, data: WritableRasterData) -> None:
        """
        Write data from process tiles into PNG file(s).

        Parameters
        ----------
        process_tile : ``BufferedTile``
            must be member of process ``TilePyramid``
        """
        data = self._prepare_array(data)

        if data.mask.all():
            logger.debug("data empty, nothing to write")
        else:
            # Convert from process_tile to output_tiles and write
            for tile in self.pyramid.intersecting(process_tile):
                out_path = self.get_path(tile)
                self.prepare_path(tile)
                out_tile = BufferedTile(tile, self.pixelbuffer)
                write_raster_window(
                    in_grid=process_tile,
                    in_data=data,
                    out_profile=self.profile(out_tile),
                    out_grid=out_tile,
                    out_path=out_path,
                )
