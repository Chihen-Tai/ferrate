#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <mach/mach.h>
static unsigned long long fp(void){ task_vm_info_data_t i; mach_msg_type_number_t c=TASK_VM_INFO_COUNT; task_info(mach_task_self(),TASK_VM_INFO,(task_info_t)&i,&c); return i.phys_footprint>>20; }
int main(){ size_t n=200<<20;
 for(int mode=0;mode<2;mode++){ char*p=mmap(0,n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANON,-1,0); memset(p,1,n);
  unsigned long long a=fp(); madvise(p,n, mode? MADV_FREE_REUSABLE : MADV_FREE);
  printf("%s: %llu -> %llu MB\n", mode?"MADV_FREE_REUSABLE":"MADV_FREE", a, fp()); munmap(p,n);} }
