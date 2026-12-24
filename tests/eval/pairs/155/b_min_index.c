int min_index(int v0_a[], int v3_n)
{
  int v1_b = 0;
  int v2_i;
  if (!(0 >= v3_n))
  {
  }
  else
    return -1;
  {
    v2_i = 1;
    while (v3_n > v2_i)
    {
      if (!(v0_a[v1_b] > v0_a[v2_i]))
      {
      }
      else
        v1_b = v2_i;
      v2_i++;
    }

  }
  return v1_b;
}


