/* SPDX-License-Identifier: MIT */
#ifndef DAPMD_JSON_OUT_H
#define DAPMD_JSON_OUT_H

#include <stdio.h>

void json_write_str(FILE *fp, const char *s);
void json_write_kv_str(FILE *fp, const char *key, const char *val, int comma);

#endif
