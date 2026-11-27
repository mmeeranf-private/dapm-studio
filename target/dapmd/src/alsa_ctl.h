/* SPDX-License-Identifier: MIT */
#ifndef DAPMD_ALSA_CTL_H
#define DAPMD_ALSA_CTL_H

#include <stdio.h>

int alsa_ctl_open(int card_index, int subscribe_events);
void alsa_ctl_close(int fd);

void alsa_ctl_emit_controls_json(FILE *fp, int fd);
int alsa_ctl_drain_events(FILE *fp, int fd, int card_index);

int alsa_ctl_set_value(int fd, unsigned int numid, const char *name,
                       const char *const *vals, size_t nvals,
                       char *err_buf, size_t err_cap, unsigned int *out_numid);

#endif
