/* macos_nic.h — macOS NIC helpers for the jmusupplicant port (GPL-3.0-or-later). */
#ifndef JMU_MACOS_NIC_H
#define JMU_MACOS_NIC_H

#include "init.h"

/* Implemented in macos_nic.c; replaces the Linux-only init_NIC_address()
   from core/src/init.c on macOS builds. */
int init_NIC_address(NIC_STRUCT *nic_info);

#endif
