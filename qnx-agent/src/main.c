#include "ipc_probe.h"
#include "proc_collector.h"
#include "udp_transport.h"

#include <errno.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/utsname.h>
#include <time.h>

#define DEFAULT_HOST "10.0.2.2"
#define DEFAULT_PORT 9876
#define DEFAULT_INTERVAL_MS 250

static volatile sig_atomic_t g_stop = 0;

static void handle_signal(int sig) {
    (void)sig;
    g_stop = 1;
}

static void print_usage(const char *prog) {
    fprintf(stderr,
            "Usage: %s [host_ip] [udp_port] [interval_ms] [--stress <threads>]\n"
            "Defaults: host_ip=%s udp_port=%d interval_ms=%d stress=0\n",
            prog, DEFAULT_HOST, DEFAULT_PORT, DEFAULT_INTERVAL_MS);
}

int main(int argc, char *argv[]) {
    const char *host_ip = DEFAULT_HOST;
    int port = DEFAULT_PORT;
    int interval_ms = DEFAULT_INTERVAL_MS;
    int stress_threads = 0;
    int pos_idx = 0;

    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
            print_usage(argv[0]);
            return 0;
        }
        if (strcmp(argv[i], "--stress") == 0) {
            if (i + 1 >= argc) {
                fprintf(stderr, "Error: --stress requires a thread count\n");
                return 1;
            }
            stress_threads = atoi(argv[++i]);
            if (stress_threads < 0) {
                stress_threads = 0;
            }
            continue;
        }
        if (pos_idx == 0) {
            host_ip = argv[i];
        } else if (pos_idx == 1) {
            port = atoi(argv[i]);
        } else if (pos_idx == 2) {
            interval_ms = atoi(argv[i]);
        }
        pos_idx++;
    }

    if (port <= 0 || port > 65535) {
        fprintf(stderr, "Invalid UDP port: %d\n", port);
        return 1;
    }
    if (interval_ms < 10) {
        interval_ms = 10;
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = handle_signal;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);

    ipc_probe_t probe;
    if (ipc_probe_init(&probe) != 0) {
        return 1;
    }

    udp_transport_t tx;
    if (udp_transport_init(&tx, host_ip, port) != 0) {
        ipc_probe_destroy(&probe);
        return 1;
    }

    stress_workload_t stress;
    memset(&stress, 0, sizeof(stress));
    stress.chid = -1;
    stress.coid = -1;
    if (stress_threads > 0) {
        if (stress_workload_start(&stress, stress_threads) != 0) {
            fprintf(stderr, "Warning: failed to start stress workload; continuing telemetry.\n");
            stress_threads = 0;
        }
    }

    struct utsname uts;
    char host_label[64] = "qnx-8.0-x86_64";
    if (uname(&uts) == 0) {
        snprintf(host_label, sizeof(host_label), "qnx-%.24s-%.24s", uts.release, uts.machine);
    }

    uint64_t start_mono_us = time_now_us_monotonic();
    uint64_t seq = 0;
    system_snapshot_t snap;

    printf("qnx-pulse-agent started -> udp://%s:%d every %d ms (cycles/s=%llu, stress=%d)\n",
           host_ip, port, interval_ms,
           (unsigned long long)probe.cycles_per_sec, stress.num_workers);
    fflush(stdout);

    /* Zero-allocation hot telemetry loop */
    while (!g_stop) {
        seq++;
        double ipc_rtt_us = ipc_probe_measure_us(&probe, seq);
        if (ipc_rtt_us < 0.0) {
            ipc_rtt_us = 0.0;
        }

        proc_collector_snapshot(&snap);
        uint64_t ts_us = time_now_us_realtime();
        uint64_t uptime_ms = (time_now_us_monotonic() - start_mono_us) / 1000ULL;

        ssize_t sent = udp_transport_send_snapshot(
            &tx, seq, ts_us, uptime_ms, host_label, ipc_rtt_us, stress.num_workers, &snap
        );
        if (sent < 0 && errno != EAGAIN && errno != EWOULDBLOCK) {
            if (seq == 1 || (seq % 20) == 0) {
                fprintf(stderr, "sendto failed (seq=%llu): %s\n",
                        (unsigned long long)seq, strerror(errno));
            }
        } else if (seq == 1 || (seq % 20) == 0) {
            printf("[seq=%llu] rtt=%.2f us | procs=%u threads=%u | sent=%zd B\n",
                   (unsigned long long)seq, ipc_rtt_us,
                   snap.process_count, snap.thread_count, sent);
            fflush(stdout);
        }

        struct timespec req_ts;
        req_ts.tv_sec = interval_ms / 1000;
        req_ts.tv_nsec = (long)(interval_ms % 1000) * 1000000L;
        nanosleep(&req_ts, NULL);
    }

    printf("qnx-pulse-agent shutting down cleanly (sent %llu packets).\n",
           (unsigned long long)seq);
    fflush(stdout);

    stress_workload_stop(&stress);
    udp_transport_close(&tx);
    ipc_probe_destroy(&probe);
    return 0;
}
