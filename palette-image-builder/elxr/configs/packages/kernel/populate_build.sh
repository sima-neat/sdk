#!/bin/sh
[ ! -f ${1} ] && echo $(expr ${2} - 1 2>/dev/null) > ${1} || exit 0
