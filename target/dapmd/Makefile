# SPDX-License-Identifier: MIT
ifeq ($(origin CC), default)
  CC = $(CROSS_COMPILE)gcc
endif
PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
DESTDIR ?=
DAPMD_VERSION ?= 0.1.0

BASE_CFLAGS := -std=c11 -D_POSIX_C_SOURCE=200809L -DDAPMD_VERSION=\"$(DAPMD_VERSION)\" -Wall -Wextra -Werror -Isrc
CFLAGS ?= -O2
ALL_CFLAGS = $(BASE_CFLAGS) $(CFLAGS)
LDFLAGS ?=

SRCS = src/main.c src/json_out.c src/debugfs.c src/alsa_ctl.c src/cmd_parse.c
OBJS = $(SRCS:.c=.o)
TARGET = dapmd
CTL_TEST_BIN = tests/test_alsa_ctl
TEST_RUNNER ?=

all: $(TARGET)

$(TARGET): $(OBJS)
	$(CC) $(ALL_CFLAGS) -o $@ $^ $(LDFLAGS)

static: LDFLAGS += -static
static: $(TARGET)

%.o: %.c
	$(CC) $(ALL_CFLAGS) -c -o $@ $<

$(CTL_TEST_BIN): tests/test_alsa_ctl.c src/alsa_ctl.o src/json_out.o src/cmd_parse.o
	$(CC) $(ALL_CFLAGS) -Wl,--wrap=ioctl -o $@ $^ $(LDFLAGS)

install: $(TARGET)
	install -d $(DESTDIR)$(BINDIR)
	install -m 0755 $(TARGET) $(DESTDIR)$(BINDIR)/$(TARGET)

uninstall:
	rm -f $(DESTDIR)$(BINDIR)/$(TARGET)

clean:
	rm -f $(OBJS) $(TARGET) $(CTL_TEST_BIN)

test: $(TARGET) $(CTL_TEST_BIN)
	$(TEST_RUNNER) ./$(CTL_TEST_BIN)
	DAPMD_RUNNER="$(TEST_RUNNER)" ./tests/test_dapmd.sh

test-asan: clean
	$(MAKE) CFLAGS="-O1 -g -fno-omit-frame-pointer -fsanitize=address,undefined" \
		LDFLAGS="-fsanitize=address,undefined" test

.PHONY: all static install uninstall clean test test-asan
