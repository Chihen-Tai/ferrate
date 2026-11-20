#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <malloc/malloc.h>
#include <mach/mach.h>
static unsigned long long fp(void){ task_vm_info_data_t i; mach_msg_type_number_t c=TASK_VM_INFO_COUNT; task_info(mach_task_self(),TASK_VM_INFO,(task_info_t)&i,&c); return i.phys_footprint>>20; }
int main(int argc,char**argv){ size_t sz=atol(argv[1]); void*p[200];
 printf("start %llu MB\n",fp());
 for(int i=0;i<200;i++){p[i]=malloc(sz); memset(p[i],1,sz);} printf("alloc %llu MB\n",fp());
 for(int i=0;i<200;i++) free(p[i]); printf("freed %llu MB\n",fp());
 size_t r=malloc_zone_pressure_relief(NULL,0); printf("relief released %zu MB -> %llu MB\n",r>>20,fp()); }
