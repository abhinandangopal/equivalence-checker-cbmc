int is_sorted(int v0_a[], int v2_n)
{
  int v1_i;
  for (v1_i = 0; (v1_i + 1) < v2_n; v1_i++)
  {
    if (v0_a[v1_i] > v0_a[v1_i + 1])
      return 0;
  }

  return 1;
}


