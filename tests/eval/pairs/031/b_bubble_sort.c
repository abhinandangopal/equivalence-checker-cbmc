void bubble_sort(int a[], int n)
{
  int i;
  int j;
  for (i = 0; i < n; i++)
  {
    for (j = 0; (j + 1) < (n - i); j++)
    {
      if (!(a[j] > a[j + 1]))
      {
      }
      else
      {
        int t = a[j];
        a[j] = a[j + 1];
        a[j + 1] = t;
      }
    }

  }

}


