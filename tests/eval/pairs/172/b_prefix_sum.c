void prefix_sum(int a[], int n)
{
  int i;
  {
    i = 1;
    while (i < n)
    {
      a[i] = a[i] + a[i - 1];
      i++;
    }

  }
}


