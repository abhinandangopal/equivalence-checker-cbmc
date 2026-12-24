int min_index(int v0_a[], int v3_n)
{
  int v1_b = 0;
  int v2_i;
  if (v3_n <= 0)
    return -1;
  for (v2_i = 1; v2_i < v3_n; v2_i++)
  {
    if (v0_a[v2_i] < v0_a[v1_b])
      v1_b = v2_i;
  }

  return v1_b;
}


