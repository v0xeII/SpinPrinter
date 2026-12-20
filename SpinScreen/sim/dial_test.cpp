#include "../SpinScreen/dial.h"
#include <cassert>
#include <initializer_list>
int main() {
  Dial d;
  d.prev = 3;
  for (int v : {1,3,1,0,2}) assert(!d.edge(v,4));
  assert(d.edge(3,4)==1);
  for (int v : {2,0,1}) assert(!d.edge(v,4));
  assert(d.edge(3,4)==-1);
  assert(!d.edge(0,4) && !d.edge(2,2) && d.edge(3,2)==1);
  DialButton b;
  assert(!b.poll(true,0) && !b.poll(false,10) && !b.poll(true,15));
  assert(!b.poll(true,40) && !b.poll(false,100));
  assert(b.poll(false,125)==DialButton::CLICK);
  assert(!b.poll(true,200) && !b.poll(true,225) && !b.poll(true,999));
  assert(b.poll(true,1000)==DialButton::BACK);
  assert(!b.poll(true,2000) && !b.poll(false,2010) && !b.poll(false,2035));
}
