void bubble_sort(int v0_a[], int v3_n)
{
  int v1_i;
  int v2_j;
  {
    v1_i = 0;
    while (v3_n > v1_i)
    {
      {
        v2_j = 0;
        while ((v3_n - v1_i) > (1 + v2_j))
        {
          if (!(v0_a[1 + v2_j] < v0_a[v2_j]))
          {
          }
          else
          {
            int v4_t = v0_a[v2_j];
            v0_a[v2_j] = v0_a[1 + v2_j];
            v0_a[1 + v2_j] = v4_t;
          }
          v2_j++;
        }

      }
      v1_i++;
    }

  }
}


