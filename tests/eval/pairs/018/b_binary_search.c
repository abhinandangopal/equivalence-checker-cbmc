int binary_search(int v0_a[], int v5_n, int v2_k)
{
  int v3_l = 0;
  int v1_h = v5_n - 1;
  while (v3_l <= v1_h)
  {
    int v4_m = v3_l + ((v1_h - v3_l) / 2);
    if (v0_a[v4_m] == v2_k)
      return v4_m;
    if (v0_a[v4_m] < v2_k)
      v3_l = v4_m + 1;
    else
      v1_h = v4_m - 1;
  }

  return -1;
}


