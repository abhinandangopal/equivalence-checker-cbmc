int max3(int v0_a, int v1_b, int v2_c)
{
  int v3_m = v0_a;
  if (v1_b > v3_m)
    v3_m = v1_b;
  if (v2_c > v3_m)
    v3_m = v2_c;
  return v3_m;
}


