int is_sorted(int v0_a[], int v2_n)
{
  int v1_i;
  {
    v1_i = 0;
    while (v2_n > (1 + v1_i))
    {
      if (!(v0_a[1 + v1_i] < v0_a[v1_i]))
      {
      }
      else
        return 0;
      v1_i++;
    }

  }
  return 1;
}


