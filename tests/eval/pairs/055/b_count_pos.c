int count_pos(int v0_a[], int v3_n)
{
  int v1_c = 0;
  int v2_i;
  for (v2_i = 0; v2_i < v3_n; v2_i++)
  {
    if (v0_a[v2_i] > 0)
      v1_c = v1_c + 1;
  }

  return v1_c;
}


