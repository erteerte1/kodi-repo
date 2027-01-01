# -*- coding: utf-8 -*-
"""A helyi menü (hosszan nyomott OK) „Magyar felirat törlése” pontja."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', 'lib'))

import torles  # noqa: E402

if __name__ == '__main__':
    torles.from_list(sys.listitem)
