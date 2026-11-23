#!/bin/bash
# null: process nothing.
#
# Every file stays in input/, so the whole batch goes to the unprocessed
# folder, raw, grouped by job. Useful to collect what arrives without
# touching it, or to try a pipeline's postprocess scripts.
#
# hopper process script: $1 = input folder, $2 = output folder.
exit 0
