"""Last step: remove geoprocessing history from the geodatabase metadata.

ArcGIS records every tool run (with local paths and the tool install path)
in each item's metadata. This step deletes that history and compacts the
gdb, so the published dataset carries no machine-specific paths.

  python 09_clean_metadata.py
"""
import os
import sys

import arcpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402


def items():
    yield C.GDB
    arcpy.env.workspace = C.GDB
    for t in arcpy.ListTables() or []:
        yield os.path.join(C.GDB, t)
    for fc in arcpy.ListFeatureClasses() or []:
        yield os.path.join(C.GDB, fc)
    for fd in arcpy.ListDatasets() or []:
        yield os.path.join(C.GDB, fd)
        arcpy.env.workspace = os.path.join(C.GDB, fd)
        for fc in arcpy.ListFeatureClasses() or []:
            yield os.path.join(C.GDB, fd, fc)
        for nd in arcpy.ListDatasets() or []:
            yield os.path.join(C.GDB, fd, nd)
        arcpy.env.workspace = C.GDB


def main():
    arcpy.SetLogMetadata(False)
    n = 0
    for path in list(items()):
        md = arcpy.metadata.Metadata(path)
        if md.isReadOnly:
            continue
        md.deleteContent("GPHISTORY")
        md.save()
        n += 1
    # compact so the deleted history is not left behind as free space
    arcpy.management.Compact(C.GDB)
    print(f"geoprocessing history removed from {n} items; gdb compacted")


if __name__ == "__main__":
    main()
