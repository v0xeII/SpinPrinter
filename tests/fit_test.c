// Static geometry checks use the same code as every frame in the live decoder.
#include <assert.h>
#include <stdio.h>
#include "../projector/fit.h"

static void fill(uint8_t* src, VialFit f, int x, int y, int w, int h, int color) {
  memset(src, 0, f.sw*f.sh);
  for (; h > 0; --h, ++y) memset(src + y*f.sw+x, color, w);
}

static void resized(void) {
  VialFit f = {.w=1280,.h=800,.sw=1920,.sh=1080,.source_x=267,.source=720,.x=1039,.width=240};
  uint8_t *src = malloc(f.sw*f.sh), *dst = malloc(f.w*f.h);
  FitMap m = {0};
  assert(fit_valid(&f,1280,800) && !fit_init(&m,&f));
  // A part half as wide as the vial must stay half as wide. The baked
  // offset is asymmetric and the encoded HDMI mode has a different aspect.
  fill(src,f,f.source_x+180,450,360,180,180);
  assert(!fit_frame(&m,src,dst));
  for (int y=0;y<f.h;y++)
    for (int x=0;x<f.w;x++)
      assert(dst[y*f.w+x] == (x>=1099 && x<1219 && y>=370 && y<430 ? 180 : 0));
  fill(src,f,f.source_x,0,720,1080,180);
  src[f.source_x-1] = 8; // noise never reaches the output
  assert(!fit_frame(&m,src,dst));
  for (int x=0;x<f.w;x++) assert(dst[400*f.w+x] == (x>=f.x && x<f.x+240 ? 180 : 0));
  src[f.source_x-1] = 9;
  assert(fit_frame(&m,src,dst));
  src[f.source_x-1] = 0;
  src[f.sw*f.sh-1] = 255;
  assert(fit_frame(&m,src,dst));
  fit_free(&m);
  free(src); free(dst);
}

static void odd_and_identity(void) {
  uint8_t src[321*56], dst[321*56];
  for (int span=128;span<=241;span++) {
    for (int target=128;target<=241;target+=11) {
      VialFit f = {321,56,321,56,(321-span)/2+11,span,span%2 ? 0 : 321-target,target};
      FitMap m = {0};
      assert(fit_valid(&f,321,56) && !fit_init(&m,&f));
      fill(src,f,f.source_x,18,span,20,191);
      assert(!fit_frame(&m,src,dst));
      for (int y=0;y<f.h;y++) {
        for (int x=0;x<f.w;x++) {
          if (x<f.x || x>=f.x+target) assert(dst[y*f.w+x]==0);
          else if (y==28) assert(dst[y*f.w+x]==191);
        }
      }
      if (span==target) {
        for (int i=0;i<56;i++) {
          for (int j=0;j<span;j++) src[i*f.sw+f.source_x+j] = (uint8_t)(i*17+j);
        }
        assert(!fit_frame(&m,src,dst));
        for (int i=0;i<56;i++) assert(!memcmp(src+i*f.sw+f.source_x,dst+i*f.w+f.x,span));
      }
      fit_free(&m);
    }
  }
}

static void enlarge(void) {
  VialFit f = {100,100,100,100,4,40,20,80};
  uint8_t src[10000], dst[10000];
  FitMap m = {0};
  assert(fit_valid(&f,100,100) && !fit_init(&m,&f));
  fill(src,f,4,40,40,20,200);
  assert(!fit_frame(&m,src,dst));
  // Bilinear sampling: interior stays at full intensity, boundaries
  // interpolate between adjacent rows, every column outside is black.
  assert(!dst[28*100+33] && dst[29*100+33]==50 && dst[30*100+33]==150 && dst[31*100+33]==200);
  assert(!dst[50*100+19] && dst[50*100+20]==200 && dst[50*100+99]==200);
  src[3*100+9]=20; // a tall part would have been silently cropped
  assert(fit_frame(&m,src,dst));
  fit_free(&m);
  f.x++;
  assert(!fit_valid(&f,100,100));
  f.x--;
  assert(!fit_valid(&f,99,100));
  f.source_x=-1;
  assert(!fit_valid(&f,100,100));
  f.source_x=0;
  f.source=0;
  assert(!fit_valid(&f,100,100));
}

int main(void) {
  resized();
  odd_and_identity();
  enlarge();
  puts("Vial geometry, spill detection and black borders passed.");
}
