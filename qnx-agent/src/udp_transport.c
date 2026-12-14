#include "udp_transport.h"

#include <arpa/inet.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int udp_transport_init(udp_transport_t *tx, const char *host_ip, int port) {
    if (!tx || !host_ip || port <= 0 || port > 65535) {
        return -1;
    }
    memset(tx, 0, sizeof(*tx));
    tx->sockfd = -1;

    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) {
        perror("socket");
        return -1;
    }

    /* Non-blocking UDP socket so telemetry transmission never stalls the RTOS loop */
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags >= 0) {
        (void)fcntl(fd, F_SETFL, flags | O_NONBLOCK);
    }

    tx->dest_addr.sin_family = AF_INET;
    tx->dest_addr.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, host_ip, &tx->dest_addr.sin_addr) != 1) {
        fprintf(stderr, "Invalid destination IP: %s\n", host_ip);
        close(fd);
        return -1;
    }

    tx->sockfd = fd;
    return 0;
}

ssize_t udp_transport_send_snapshot(udp_transport_t *tx,
                                    uint64_t seq,
                                    uint64_t ts_us,
                                    uint64_t uptime_ms,
                                    const char *host_label,
                                    double ipc_rtt_us,
                                    int stress_threads,
                                    const system_snapshot_t *snap) {
    if (!tx || tx->sockfd < 0 || !snap) {
        return -1;
    }

    int pos = snprintf(
        tx->json_buf, sizeof(tx->json_buf),
        "{\"seq\":%llu,\"timestamp_us\":%llu,\"uptime_ms\":%llu,\"source\":\"qnx-real\","
        "\"host\":\"%s\",\"stress_threads\":%d,\"ipc_rtt_us\":%.2f,"
        "\"process_count\":%u,\"thread_count\":%u,\"chancons\":%u,\"fdcons\":%u,"
        "\"free_mem_kb\":%llu,\"threads_by_state\":{"
        "\"RUNNING\":%u,\"READY\":%u,\"SEND\":%u,\"RECEIVE\":%u,\"REPLY\":%u,"
        "\"NANOSLEEP\":%u,\"MUTEX\":%u,\"CONDVAR\":%u,\"SEM\":%u,"
        "\"SIGWAITINFO\":%u,\"INTR\":%u,\"OTHER\":%u},\"top_processes\":[",
        (unsigned long long)seq,
        (unsigned long long)ts_us,
        (unsigned long long)uptime_ms,
        host_label ? host_label : "qnx-8.0-x86_64",
        stress_threads,
        ipc_rtt_us,
        snap->process_count,
        snap->thread_count,
        snap->chancons,
        snap->fdcons,
        (unsigned long long)snap->free_mem_kb,
        snap->states.running,
        snap->states.ready,
        snap->states.send,
        snap->states.receive,
        snap->states.reply,
        snap->states.nanosleep,
        snap->states.mutex,
        snap->states.condvar,
        snap->states.sem,
        snap->states.sigwaitinfo,
        snap->states.intr,
        snap->states.other
    );

    if (pos <= 0 || pos >= (int)sizeof(tx->json_buf) - 16) {
        return -1;
    }

    for (int i = 0; i < snap->top_proc_count; ++i) {
        int rem = (int)sizeof(tx->json_buf) - pos - 4;
        if (rem <= 0) {
            break;
        }
        int written = snprintf(
            tx->json_buf + pos, (size_t)rem,
            "%s{\"pid\":%d,\"name\":\"%s\",\"threads\":%u,\"prio\":%u,\"policy\":\"%s\"}",
            (i > 0) ? "," : "",
            (int)snap->top_procs[i].pid,
            snap->top_procs[i].name,
            snap->top_procs[i].threads,
            (unsigned int)snap->top_procs[i].prio,
            snap->top_procs[i].policy
        );
        if (written < 0 || written >= rem) {
            break;
        }
        pos += written;
    }

    pos += snprintf(tx->json_buf + pos, sizeof(tx->json_buf) - (size_t)pos, "]}");

    return sendto(tx->sockfd, tx->json_buf, (size_t)pos, 0,
                  (const struct sockaddr *)&tx->dest_addr, sizeof(tx->dest_addr));
}

void udp_transport_close(udp_transport_t *tx) {
    if (!tx) {
        return;
    }
    if (tx->sockfd >= 0) {
        close(tx->sockfd);
        tx->sockfd = -1;
    }
}
