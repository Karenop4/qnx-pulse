#ifndef QNX_PULSE_UDP_TRANSPORT_H
#define QNX_PULSE_UDP_TRANSPORT_H

#include "proc_collector.h"

#include <netinet/in.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#define UDP_JSON_BUF_SIZE 1400

typedef struct {
    int sockfd;
    struct sockaddr_in dest_addr;
    char json_buf[UDP_JSON_BUF_SIZE];
} udp_transport_t;

int udp_transport_init(udp_transport_t *tx, const char *host_ip, int port);
ssize_t udp_transport_send_snapshot(udp_transport_t *tx,
                                    uint64_t seq,
                                    uint64_t ts_us,
                                    uint64_t uptime_ms,
                                    const char *host_label,
                                    double ipc_rtt_us,
                                    int stress_threads,
                                    const system_snapshot_t *snap);
void udp_transport_close(udp_transport_t *tx);

#endif /* QNX_PULSE_UDP_TRANSPORT_H */
