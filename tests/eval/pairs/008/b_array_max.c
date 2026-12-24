int array_max(int v0_a[], int v3_n)
{
  int v2_m;
  int v1_i;
  if (v3_n <= 0)
    return 0;
  v2_m = v0_a[0];
  for (v1_i = 1; v1_i < v3_n; v1_i++)
  {
    if (v0_a[v1_i] > v2_m)
      v2_m = v0_a[v1_i];
  }

  return v2_m;
}


