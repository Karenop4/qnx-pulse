QCC ?= qcc
TARGET_ARCH ?= gcc_ntox86_64
CFLAGS := -V$(TARGET_ARCH) -O2 -Wall -Wextra -Werror -std=gnu11
LDFLAGS := -V$(TARGET_ARCH)
LDLIBS := -lsocket

BIN := qnx-pulse-agent
SRCS := src/main.c src/proc_collector.c src/ipc_probe.c src/udp_transport.c
OBJS := $(SRCS:.c=.o)

.PHONY: all clean

all: $(BIN)

$(BIN): $(OBJS)
	$(QCC) $(LDFLAGS) -o $@ $(OBJS) $(LDLIBS)

src/%.o: src/%.c
	$(QCC) $(CFLAGS) -c -o $@ $<

clean:
	rm -f $(BIN) $(OBJS)
