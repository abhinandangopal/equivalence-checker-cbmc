void prefix_sum(int v0_a[], int v2_n)
{
  int v1_i;
  {
    v1_i = 1;
    while (v2_n > v1_i)
    {
      v0_a[v1_i] = v0_a[v1_i - 1] + v0_a[v1_i];
      v1_i++;
    }

  }
}


