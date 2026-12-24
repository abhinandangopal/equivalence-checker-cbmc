int second_max(int v0_a[], int v3_n)
{
  int v1_f = -10000;
  int v4_s = -10000;
  int v2_i;
  {
    v2_i = 0;
    while (v3_n > v2_i)
    {
      if (!(v1_f < v0_a[v2_i]))
        if (!((v4_s < v0_a[v2_i]) && (v1_f > v0_a[v2_i])))
      {
      }
      else
      {
        v4_s = v0_a[v2_i];
      }
      else
      {
        v4_s = v1_f;
        v1_f = v0_a[v2_i];
      }
      v2_i++;
    }

  }
  return v4_s;
}


