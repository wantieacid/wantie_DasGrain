import nuke

if nuke.NUKE_VERSION_MAJOR >= 16:
    nuke.menu("Nodes").addCommand("wantie/wantie_DasGrain",
                                 "import wantie_grain; wantie_grain.create()")
