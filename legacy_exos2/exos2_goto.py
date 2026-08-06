#!/usr/bin/python3

from exos2 import *
import sys

if __name__   =='__main__':
  assert len(sys.argv)==3, 'need exactly two arguments RA and DEC'

  ra = float(sys.argv[1])
  de = float(sys.argv[2])

  write_float_command('goto', ra, de)
  read_float()
