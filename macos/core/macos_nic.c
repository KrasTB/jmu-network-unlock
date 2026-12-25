/*
 * macos_nic.c — macOS implementation of init_NIC_address() for jmusupplicant.
 *
 * Part of the macOS port of KrasTB/jmu-network-unlock.
 * Licensed GPL-3.0-or-later (same as the combined authentication core).
 *
 * Why this file exists: the POSIX init_NIC_address() in core/src/init.c uses
 * Linux-only ioctls (SIOCGIFHWADDR / SIOCGIFADDR / SIOCGIFNETMASK) and
 * struct ifreq.ifr_hwaddr, which do not exist on macOS. The macOS build
 * (see core/patch_core.py) skips that function and uses this one instead.
 *
 *   MAC     : getifaddrs() + AF_LINK (struct sockaddr_dl + LLADDR)
 *   IP/mask : getifaddrs() + AF_INET (ifa_addr / ifa_netmask)
 *   gateway : sysctl NET_RT_DUMP, default route (best effort; left
 *             untouched when the user passed -g or when lookup fails)
 */
#include "init.h"

#include <ifaddrs.h>
#include <net/if_dl.h>
#include <net/if.h>
#include <net/route.h>
#include <sys/sysctl.h>

#ifndef RT_ROUNDUP
#define RT_ROUNDUP(a) ((a) > 0 ? (1 + (((a) - 1) | (sizeof(long) - 1))) : sizeof(long))
#endif

/* Look up the default route's gateway, preferring one bound to `ifname`. */
static int macos_default_gateway(const char *ifname, struct in_addr *gw)
{
    int mib[6] = {CTL_NET, PF_ROUTE, 0, AF_INET, NET_RT_DUMP, 0};
    size_t len = 0;
    char *buf = NULL, *p, *end;
    unsigned int want_index = if_nametoindex(ifname);
    int found = -1;

    if (sysctl(mib, 6, NULL, &len, NULL, 0) == -1 || len == 0)
        return -1;
    buf = (char *)malloc(len);
    if (buf == NULL)
        return -1;
    if (sysctl(mib, 6, buf, &len, NULL, 0) == -1) {
        free(buf);
        return -1;
    }

    p = buf;
    end = buf + len;
    while (p + sizeof(struct rt_msghdr) <= end) {
        struct rt_msghdr *rtm = (struct rt_msghdr *)p;
        struct sockaddr *sa, *dst = NULL, *gateway = NULL;
        int i;

        if (rtm->rtm_msglen == 0)
            break;
        if (p + rtm->rtm_msglen > end)
            break;
        if (rtm->rtm_version == RTM_VERSION &&
            (rtm->rtm_flags & RTF_GATEWAY) &&
            (rtm->rtm_addrs & RTA_DST) &&
            (rtm->rtm_addrs & RTA_GATEWAY)) {
            sa = (struct sockaddr *)(rtm + 1);
            for (i = 0; i < RTAX_MAX; i++) {
                if (rtm->rtm_addrs & (1 << i)) {
                    if (i == RTAX_DST)
                        dst = sa;
                    if (i == RTAX_GATEWAY)
                        gateway = sa;
                    sa = (struct sockaddr *)((char *)sa +
                        RT_ROUNDUP(sa->sa_len));
                }
            }
            if (dst != NULL && gateway != NULL &&
                dst->sa_family == AF_INET && gateway->sa_family == AF_INET &&
                ((struct sockaddr_in *)dst)->sin_addr.s_addr == 0) {
                /* Default route (destination 0.0.0.0). */
                if (want_index != 0 && rtm->rtm_index == want_index) {
                    *gw = ((struct sockaddr_in *)gateway)->sin_addr;
                    free(buf);
                    return 0;
                }
                if (found != 0) {
                    *gw = ((struct sockaddr_in *)gateway)->sin_addr;
                    found = 0;  /* keep looking for our own interface */
                }
            }
        }
        p += rtm->rtm_msglen;
    }
    free(buf);
    return found;
}

int init_NIC_address(NIC_STRUCT *nic_info)
{
    extern char *user_input_ipaddr;
    extern char *user_input_mask;
    struct ifaddrs *ifaddr = NULL, *ifa;
    int got_mac = 0, got_ip = 0, got_mask = 0;

    if (getifaddrs(&ifaddr) == -1) {
        fprintf(stderr, "getifaddrs failed: %s\n", strerror(errno));
        return -1;
    }

    for (ifa = ifaddr; ifa != NULL; ifa = ifa->ifa_next) {
        if (ifa->ifa_name == NULL ||
            strcmp(ifa->ifa_name, nic_info->nic_name) != 0)
            continue;
        if (ifa->ifa_addr == NULL)
            continue;

        if (ifa->ifa_addr->sa_family == AF_LINK) {
            struct sockaddr_dl *sdl = (struct sockaddr_dl *)ifa->ifa_addr;
            if (sdl->sdl_alen == MAC_LENGTH) {
                memcpy(nic_info->nic_MAC, LLADDR(sdl), MAC_LENGTH);
                got_mac = 1;
            }
        } else if (ifa->ifa_addr->sa_family == AF_INET) {
            struct sockaddr_in *sin = (struct sockaddr_in *)ifa->ifa_addr;
            if (user_input_ipaddr == NULL) {
                nic_info->ipaddr = sin->sin_addr;
                got_ip = 1;
            }
            if (ifa->ifa_netmask != NULL && user_input_mask == NULL) {
                struct sockaddr_in *mask =
                    (struct sockaddr_in *)ifa->ifa_netmask;
                nic_info->netmask = mask->sin_addr;
                got_mask = 1;
            }
        }
    }
    freeifaddrs(ifaddr);

    if (user_input_ipaddr != NULL) {
        nic_info->ipaddr.s_addr = inet_addr(user_input_ipaddr);
        got_ip = 1;
    }
    if (user_input_mask != NULL) {
        nic_info->netmask.s_addr = inet_addr(user_input_mask);
        got_mask = 1;
    }

    /* Gateway: only fill it when the user did not pass -g
       (init_login_config() leaves it at INADDR_NONE in that case). */
    if (nic_info->gateway.s_addr == INADDR_NONE) {
        struct in_addr gw;
        if (macos_default_gateway(nic_info->nic_name, &gw) == 0)
            nic_info->gateway = gw;
    }

    if (!got_mac) {
        fprintf(stderr, "could not read MAC address for %s\n",
                nic_info->nic_name);
        return -1;
    }
    if (!got_ip || !got_mask) {
        fprintf(stderr, "could not read IP/mask for %s\n",
                nic_info->nic_name);
        return -1;
    }

#if defined(DEBUG)
    printf("MAC: %02X:%02X:%02X:%02X:%02X:%02X\n",
           nic_info->nic_MAC[0], nic_info->nic_MAC[1], nic_info->nic_MAC[2],
           nic_info->nic_MAC[3], nic_info->nic_MAC[4], nic_info->nic_MAC[5]);
    printf("IP: %s\n", inet_ntoa(nic_info->ipaddr));
    printf("MASK: %s\n", inet_ntoa(nic_info->netmask));
    printf("GATEWAY: %s\n", inet_ntoa(nic_info->gateway));
#endif

    return 0;
}
