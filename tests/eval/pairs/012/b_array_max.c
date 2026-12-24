int array_max(int v0_a[], int v3_n)
{
  int v2_m;
  int v1_i;
  if (!(0 >= v3_n))
  {
  }
  else
    return 0;
  v2_m = v0_a[0];
  {
    v1_i = 1;
    while (v3_n > v1_i)
    {
      if (!(v2_m < v0_a[v1_i]))
      {
      }
      else
        v2_m = v0_a[v1_i];
      v1_i++;
    }

  }
  return v2_m;
}


