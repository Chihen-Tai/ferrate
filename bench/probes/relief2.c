#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <malloc/malloc.h>
#include <mach/mach.h>
static unsigned long long fp(void){ task_vm_info_data_t i; mach_msg_type_number_t c=TASK_VM_INFO_COUNT; task_info(mach_task_self(),TASK_VM_INFO,(task_info_t)&i,&c); return i.phys_footprint>>20; }
int main(){ void*p[200];
 for(int i=0;i<200;i++){p[i]=malloc(1<<20); memset(p[i],1,1<<20);} printf("alloc %llu\n",fp());
 for(int i=0;i<200;i++) free(p[i]); printf("freed %llu\n",fp());
 malloc_zone_t **zones; unsigned n; malloc_get_all_zones(mach_task_self(),NULL,(vm_address_t**)&zones,&n);
 size_t tot=0; for(unsigned i=0;i<n;i++){ printf(" zone %s\n", malloc_get_zone_name(zones[i])); tot+=malloc_zone_pressure_relief(zones[i],0);} printf("relief all zones %zu -> %llu\n",tot>>20,fp());
 sleep(5); printf("after 5s %llu\n",fp()); }
