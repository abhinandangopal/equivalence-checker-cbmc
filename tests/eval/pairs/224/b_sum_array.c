int sum_array(int v0_a[], int v2_n)
{
  int v3_s = 0;
  int v1_i;
  {
    v1_i = 0;
    while (v2_n > v1_i)
    {
      v3_s = v0_a[v1_i] + v3_s;
      v1_i++;
    }

  }
  return v3_s;
}


