#!/usr/bin/python3

from astropy.coordinates import SkyCoord
import sys

coords = SkyCoord.from_name(sys.argv[1])
print(coords.ra.hourangle, coords.dec.deg)

