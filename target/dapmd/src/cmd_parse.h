/* SPDX-License-Identifier: MIT */
#ifndef DAPMD_CMD_PARSE_H
#define DAPMD_CMD_PARSE_H

#include <stddef.h>

#define DAPMD_MAX_VALS 32

typedef struct {
    long id;
    int has_id;
    char cmd[64];
    char card[256];
    long numid;
    int has_numid;
    char name[128];
    char values[DAPMD_MAX_VALS][128];
    size_t nvalues;
} dapmd_host_cmd;

int dapmd_parse_host_cmd(const char *json, dapmd_host_cmd *out);

#endif
