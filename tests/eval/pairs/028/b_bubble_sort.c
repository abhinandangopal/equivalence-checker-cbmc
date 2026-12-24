void bubble_sort(int v0_a[], int v3_n)
{
  int v1_i;
  int v2_j;
  for (v1_i = 0; v1_i < v3_n; v1_i++)
  {
    for (v2_j = 0; (v2_j + 1) < (v3_n - v1_i); v2_j++)
    {
      if (v0_a[v2_j] > v0_a[v2_j + 1])
      {
        int v4_t = v0_a[v2_j];
        v0_a[v2_j] = v0_a[v2_j + 1];
        v0_a[v2_j + 1] = v4_t;
      }
    }

  }

}


