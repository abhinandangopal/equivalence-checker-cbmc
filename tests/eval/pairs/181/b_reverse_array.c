void reverse_array(int v0_a[], int v3_n)
{
  int v1_i = 0;
  int v2_j = v3_n - 1;
  while (v1_i < v2_j)
  {
    int v4_t = v0_a[v1_i];
    v0_a[v1_i] = v0_a[v2_j];
    v0_a[v2_j] = v4_t;
    v1_i++;
    v2_j--;
  }

}


