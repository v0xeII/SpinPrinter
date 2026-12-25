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
  // Single click: debounced release at 125 ms, CLICK fires after 280 ms window (405 ms)
  assert(!b.poll(true,0) && !b.poll(false,10) && !b.poll(true,15));
  assert(!b.poll(true,40) && !b.poll(false,100));
  assert(!b.poll(false,125) && !b.poll(false,404));
  assert(b.poll(false,405)==DialButton::CLICK);
  // Double click: 2nd press within 280 ms fires BACK immediately on debounced press, no CLICK
  assert(!b.poll(true,500) && !b.poll(true,525) && !b.poll(false,560) && !b.poll(false,585));
  assert(!b.poll(true,800) && b.poll(true,825)==DialButton::BACK);
  assert(!b.poll(false,860) && !b.poll(false,885) && !b.poll(false,1300));
  // Long hold (>= 800 ms) still fires BACK
  assert(!b.poll(true,1400) && !b.poll(true,1425) && !b.poll(true,2199));
  assert(b.poll(true,2200)==DialButton::BACK);
  assert(!b.poll(true,3200) && !b.poll(false,3210) && !b.poll(false,3235));
}
