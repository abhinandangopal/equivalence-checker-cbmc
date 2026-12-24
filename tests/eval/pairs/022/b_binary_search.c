int binary_search(int v0_a[], int v5_n, int v2_k)
{
  int v3_l = 0;
  int v1_h = v5_n - 1;
  while (v1_h >= v3_l)
  {
    int v4_m = ((v1_h - v3_l) / 2) + v3_l;
    if (!(v2_k == v0_a[v4_m]))
    {
    }
    else
      return v4_m;
    if (!(v2_k > v0_a[v4_m]))
      v1_h = v4_m - 1;
    else
      v3_l = 1 + v4_m;
  }

  return -1;
}


